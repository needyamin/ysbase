#!/usr/bin/env python3
"""ORM matrix: SQLAlchemy 2.x + psycopg 3 against live YSBASE.

Exercises ORM-generated DDL (Base.metadata.create_all), session CRUD,
filtered/ordered SELECT, aggregate, UPDATE, transaction rollback and DELETE.
"""
import sys

from sqlalchemy import Float, create_engine, func, select, text
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

TABLE = "orm_items_sqlalchemy"


class Base(DeclarativeBase):
    pass


class Item(Base):
    __tablename__ = TABLE
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    name: Mapped[str] = mapped_column(nullable=False)
    qty: Mapped[int] = mapped_column(nullable=False)
    price: Mapped[float | None] = mapped_column(Float, nullable=True)
    active: Mapped[bool] = mapped_column(nullable=False)


def main() -> int:
    url = sys.argv[1]
    engine = create_engine(url, echo=False)
    try:
        with engine.begin() as conn:
            conn.execute(text(f"DROP TABLE IF EXISTS {TABLE}"))
        Base.metadata.create_all(engine)
        with Session(engine) as s:
            s.add_all([
                Item(id=1, name="alpha", qty=5, price=9.5, active=True),
                Item(id=2, name="beta", qty=2, price=3.25, active=False),
                Item(id=3, name="gamma", qty=7, price=1.5, active=True),
            ])
            s.commit()
            rows = s.scalars(select(Item).where(Item.active == True).order_by(Item.id)).all()  # noqa: E712
            assert [r.id for r in rows] == [1, 3], f"filter/order got {[r.id for r in rows]}"
            total = s.scalar(select(func.sum(Item.qty)))
            assert int(total) == 14, f"sum(qty)={total}"
            it = s.get(Item, 1)
            assert it is not None and it.name == "alpha"
            it.qty = 6
            it.price = 10.0
            s.commit()
            s.expire_all()
            it = s.get(Item, 1)
            assert it.qty == 6 and abs(it.price - 10.0) < 1e-9, f"update got {it.qty}/{it.price}"
            # transaction rollback
            s.add(Item(id=99, name="temp", qty=1, price=0.0, active=True))
            s.flush()
            s.rollback()
            cnt = int(s.scalar(select(func.count()).select_from(Item)))
            assert cnt == 3, f"rollback count={cnt}"
            # delete
            s.delete(s.get(Item, 2))
            s.commit()
            ids = list(s.scalars(select(Item.id).order_by(Item.id)).all())
            assert ids == [1, 3], f"after delete ids={ids}"
        engine.dispose()
        print("ORM_SQLALCHEMY_OK steps=7 schema=create_all")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"ORM_SQLALCHEMY_FAIL: {type(e).__name__}: {str(e)[:400]}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
