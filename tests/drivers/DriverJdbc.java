// tests/drivers/DriverJdbc.java
// CI driver test for PostgreSQL JDBC against a running `ysbased serve`.
import java.sql.*;

public class DriverJdbc {
    public static void main(String[] args) throws Exception {
        String addr = args.length > 0 ? args[0] : "127.0.0.1:5432";
        String sslmode = System.getenv("YSBASE_SSLMODE");
        if (sslmode == null || sslmode.isEmpty()) sslmode = "disable";
        String url = "jdbc:postgresql://" + addr + "/ysbase?sslmode=" + sslmode;
        try (Connection conn = DriverManager.getConnection(url, "ysbase", "dev");
             Statement st = conn.createStatement()) {
            st.execute("CREATE TABLE drv_jdbc (id INT8 PRIMARY KEY, name TEXT) MODE CACHE");
            try (PreparedStatement ps = conn.prepareStatement("INSERT INTO drv_jdbc (id, name) VALUES (?, ?)")) {
                ps.setLong(1, 1L);
                ps.setString(2, "jdbc-ok");
                ps.executeUpdate();
            }
            try (PreparedStatement ps = conn.prepareStatement("SELECT name FROM drv_jdbc WHERE id = ?")) {
                ps.setLong(1, 1L);
                try (ResultSet rs = ps.executeQuery()) {
                    if (!rs.next() || !"jdbc-ok".equals(rs.getString(1))) {
                        throw new RuntimeException("unexpected row");
                    }
                }
            }
            st.execute("DROP TABLE drv_jdbc");
        }
        System.out.println("DRIVER_JDBC_OK");
    }
}
