# ADR-001: Storage Page & Segment Format (`16 KiB` / `2 MiB`)

- **Status:** Accepted (Phase 0 Spike S3 verified)
- **Date:** 2026-12-26

## Context
Spid3r enforces a hard `16,777,216` byte (`16 MiB`) cap on individual `Bytes` values (`max_bytes_limit()`). Meanwhile, flat `1–4 MiB` immutable blocks cause 64x–256x read amplification on cold point lookups.

## Decision
1. **Immutable Segment Size:** `2 MiB` (`2,097,152` bytes) per segment file — safely below the `16 MiB` cap and optimized for sequential NVMe flushes.
2. **Sub-Page Size:** `16 KiB` (`16,384` bytes), `128` pages per `2 MiB` segment. Each page ends with a **Castagnoli `crc32c`** checksum (`4` bytes LE) over bytes `[0..16380]` (or `[0..stored_len-4]` for compressed cold pages).
3. **Trailer Page Index & Bloom Filter:** Every segment includes a trailer mapping page offsets to min-key fence pointers (held in RAM for active segments) plus a per-segment Bloom filter so negative point lookups skip disk I/O completely.
4. **Cold-Page Compression:** Use raw **RFC 1951 `deflate`/`inflate`** (NOT `zlib`) because page integrity is already verified by `crc32c` (avoiding redundant Adler-32 overhead).
5. **Skip-Compression Threshold:** Store a page uncompressed (`SKIP_RAW`) whenever `compressed_len >= 0.90 * raw_len`.
6. **Wire Chunk Cap:** Cap `pgwire` frames and streaming chunks at `1 MiB` (`1,048,576` bytes), keeping peak `Bytes` allocations 16x below the `16 MiB` limit.

## Evidence (Phase 0 Spike S3 — `build/spike_s3_compress.exe`)
| Workload (`16 KiB` page) | `zlib` size / ratio | `zlib` comp / decomp | `deflate` size / ratio | `deflate` comp / decomp | Policy |
| :--- | :--- | :--- | :--- | :--- | :--- |
| A: Structured JSON rows | `210 B` (`78.0x`) | `77.5` / `285.5 MB/s` | `204 B` (`80.3x`) | `88.2` / `663.5 MB/s` | `COMPRESS` |
| B: Mixed text + numeric | `3,542 B` (`4.63x`) | `32.5` / `132.0 MB/s` | `3,536 B` (`4.63x`) | `37.7` / `184.8 MB/s` | `COMPRESS` |
| C: High-entropy CSPRNG | `16,429 B` (`100.3%`) | `32.5` / `43.3 MB/s` | `16,423 B` (`100.2%`) | `34.2` / `49.9 MB/s` | `SKIP_RAW` |

- `20 MiB` logical stream verified using `1 MiB` wire chunks (`max_bytes_seen=1,048,576 < 16,777,216`).
- `128/128` `16 KiB` pages in a `2 MiB` segment round-tripped with `crc32c=OK`.

## Consequences
- Cold point lookups read exactly `1 x 16 KiB` page (128x less read amplification than a `2 MiB` block).
- `deflate` decompresses **2.3x faster** than `zlib` on structured pages (`663.5` vs `285.5 MB/s`) with slightly smaller output.
- Encrypted or random blobs automatically bypass compression CPU waste via `SKIP_RAW`.
