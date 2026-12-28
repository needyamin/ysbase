// ORM matrix: Hibernate ORM 6.6 + pgjdbc against live YSBASE.
// hbm2ddl.auto=create (Hibernate-generated DDL), persist, HQL query,
// HQL aggregate, get, dirty-checking update, rollback and delete.

import jakarta.persistence.Column;
import jakarta.persistence.Entity;
import jakarta.persistence.Id;
import jakarta.persistence.Table;
import java.util.List;
import org.hibernate.Session;
import org.hibernate.SessionFactory;
import org.hibernate.Transaction;
import org.hibernate.cfg.Configuration;

@Entity
@Table(name = "orm_items_hibernate")
class Item {
    @Id
    @Column(name = "id")
    private long id;

    @Column(name = "name", nullable = false)
    private String name;

    @Column(name = "qty", nullable = false)
    private int qty;

    @Column(name = "price")
    private Double price;

    @Column(name = "active", nullable = false)
    private boolean active;

    public Item() {
    }

    public Item(long id, String name, int qty, Double price, boolean active) {
        this.id = id;
        this.name = name;
        this.qty = qty;
        this.price = price;
        this.active = active;
    }

    public long getId() { return id; }
    public String getName() { return name; }
    public int getQty() { return qty; }
    public void setQty(int qty) { this.qty = qty; }
    public Double getPrice() { return price; }
    public void setPrice(Double price) { this.price = price; }
    public boolean isActive() { return active; }
}

public class OrmHibernate {
    static void fail(String msg) {
        System.out.println("ORM_HIBERNATE_FAIL: " + msg);
        System.exit(1);
    }

    static void check(boolean cond, String msg) {
        if (!cond) fail(msg);
    }

    public static void main(String[] args) {
        String url = args[0];
        try {
            Configuration cfg = new Configuration();
            cfg.setProperty("hibernate.connection.driver_class", "org.postgresql.Driver");
            cfg.setProperty("hibernate.connection.url", url);
            cfg.setProperty("hibernate.connection.username", "ysbase");
            cfg.setProperty("hibernate.connection.password", "");
            cfg.setProperty("hibernate.dialect", "org.hibernate.dialect.PostgreSQLDialect");
            cfg.setProperty("hibernate.hbm2ddl.auto", "create");
            cfg.setProperty("hibernate.temp.use_jdbc_metadata_defaults", "false");
            cfg.setProperty("hibernate.show_sql", "false");
            cfg.addAnnotatedClass(Item.class);

            try (SessionFactory sf = cfg.buildSessionFactory()) {
                try (Session s = sf.openSession()) {
                    Transaction tx = s.beginTransaction();
                    s.persist(new Item(1, "alpha", 5, 9.5, true));
                    s.persist(new Item(2, "beta", 2, 3.25, false));
                    s.persist(new Item(3, "gamma", 7, 1.5, true));
                    tx.commit();
                }

                try (Session s = sf.openSession()) {
                    List<Item> rows = s.createQuery("from Item where active = true order by id", Item.class).getResultList();
                    check(rows.size() == 2 && rows.get(0).getId() == 1 && rows.get(1).getId() == 3,
                            "filter/order mismatch: " + rows.size());
                    Long total = s.createQuery("select sum(i.qty) from Item i", Long.class).getSingleResult();
                    check(total != null && total == 14L, "sum(qty)=" + total);

                    Item one = s.get(Item.class, 1L);
                    check(one != null && "alpha".equals(one.getName()), "get mismatch");
                    Transaction tx = s.beginTransaction();
                    one.setQty(6);
                    one.setPrice(10.0);
                    tx.commit();
                }

                try (Session s = sf.openSession()) {
                    Item upd = s.get(Item.class, 1L);
                    check(upd.getQty() == 6 && Math.abs(upd.getPrice() - 10.0) < 1e-9,
                            "update got " + upd.getQty() + "/" + upd.getPrice());
                }

                try (Session s = sf.openSession()) {
                    Transaction tx = s.beginTransaction();
                    s.persist(new Item(99, "temp", 1, 0.0, true));
                    s.flush();
                    tx.rollback();
                }

                try (Session s = sf.openSession()) {
                    Long cnt = s.createQuery("select count(i) from Item i", Long.class).getSingleResult();
                    check(cnt != null && cnt == 3L, "rollback count=" + cnt);
                }

                try (Session s = sf.openSession()) {
                    Transaction tx = s.beginTransaction();
                    Item two = s.get(Item.class, 2L);
                    s.remove(two);
                    tx.commit();
                }

                try (Session s = sf.openSession()) {
                    List<Long> ids = s.createQuery("select i.id from Item i order by i.id", Long.class).getResultList();
                    check(ids.size() == 2 && ids.get(0) == 1L && ids.get(1) == 3L,
                            "after delete ids=" + ids);
                }
            }
            System.out.println("ORM_HIBERNATE_OK steps=7 schema=hbm2ddl-create");
        } catch (Throwable t) {
            String msg = t.toString();
            Throwable c = t.getCause();
            while (c != null) {
                msg += " <- " + c.toString();
                c = c.getCause();
            }
            fail(msg.length() > 500 ? msg.substring(0, 500) : msg);
        }
    }
}
