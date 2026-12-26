// tests/drivers/driver_node_pg.js
// Node.js driver check: uses node-postgres (`pg`) if installed, else runs a
// minimal raw pgwire v3 TCP handshake + query check via built-in `net`.

const net = require('net');
const target = process.argv[2] || '127.0.0.1:5432';
const [host, portStr] = target.split(':');
const port = parseInt(portStr, 10);

let pg = null;
try {
  pg = require('pg');
} catch (_) {
  pg = null;
}

if (pg) {
  (async () => {
    const sslOpt = process.env.YSBASE_SSLMODE === 'require' ? { rejectUnauthorized: false } : false;
    const client = new pg.Client({ host, port, user: 'ysbase', database: 'ysbase', ssl: sslOpt });
    await client.connect();
    await client.query('CREATE TABLE drv_node (id INT8 PRIMARY KEY, name TEXT) MODE CACHE');
    await client.query('INSERT INTO drv_node (id, name) VALUES ($1, $2)', [1, 'node-ok']);
    const res = await client.query('SELECT name FROM drv_node WHERE id = $1', [1]);
    if (res.rows[0].name !== 'node-ok') throw new Error('unexpected row');
    await client.query('DROP TABLE drv_node');
    await client.end();
    console.log('DRIVER_NODE_PG_OK');
  })().catch((err) => {
    console.error(err);
    process.exit(1);
  });
} else {
  // Minimal built-in raw pgwire v3 smoke test
  const sock = net.createConnection({ host, port }, () => {
    const body = Buffer.from('\x00\x03\x00\x00user\0ysbase\0database\0ysbase\0\0', 'binary');
    const hdr = Buffer.alloc(4);
    hdr.writeUInt32BE(4 + body.length, 0);
    sock.write(Buffer.concat([hdr, body]));
  });
  let stage = 0;
  let buf = Buffer.alloc(0);
  sock.on('data', (chunk) => {
    buf = Buffer.concat([buf, chunk]);
    while (buf.length >= 5) {
      const tag = String.fromCharCode(buf[0]);
      const len = buf.readUInt32BE(1);
      if (buf.length < 1 + len) break;
      const payload = buf.subarray(5, 1 + len);
      buf = buf.subarray(1 + len);
      if (tag === 'Z' && stage === 0) {
        stage = 1;
        const sql = Buffer.from('SELECT 1 AS n\0', 'utf8');
        const qh = Buffer.alloc(5);
        qh[0] = 81; // 'Q'
        qh.writeUInt32BE(4 + sql.length, 1);
        sock.write(Buffer.concat([qh, sql]));
      } else if (tag === 'D' && stage === 1) {
        if (!payload.includes(Buffer.from('1'))) {
          console.error('unexpected DataRow');
          process.exit(1);
        }
        stage = 2;
      } else if (tag === 'Z' && stage === 2) {
        const term = Buffer.alloc(5);
        term[0] = 88; // 'X'
        term.writeUInt32BE(4, 1);
        sock.write(term);
        sock.end();
        console.log('DRIVER_NODE_RAW_PGWIRE_OK (pg npm package not installed)');
      }
    }
  });
  sock.on('error', (err) => {
    console.error(err);
    process.exit(1);
  });
}
