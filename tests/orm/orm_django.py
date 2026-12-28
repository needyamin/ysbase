#!/usr/bin/env python3
"""ORM matrix: Django 5.x ORM + psycopg 3 against live YSBASE.

Uses Django's PostgreSQL schema editor to create the table from the model,
then model CRUD, filtered/ordered queryset, aggregate, UPDATE, atomic()
rollback and DELETE.
"""
import sys
from urllib.parse import urlparse

import django
from django.conf import settings
from django.db import connection, transaction

TABLE = "orm_items_django"


def main() -> int:
    url = urlparse(sys.argv[1])
    settings.configure(
        DATABASES={
            "default": {
                "ENGINE": "django.db.backends.postgresql",
                "NAME": url.path.lstrip("/") or "ysbase",
                "USER": url.username or "ysbase",
                "PASSWORD": url.password or "",
                "HOST": url.hostname or "127.0.0.1",
                "PORT": str(url.port or 5432),
            }
        },
        INSTALLED_APPS=["ormapp"],
        DEFAULT_AUTO_FIELD="django.db.models.BigAutoField",
        USE_TZ=True,
        TIME_ZONE="UTC",
    )
    django.setup()
    from ormapp.models import Item  # noqa: E402

    try:
        with connection.cursor() as cur:
            cur.execute(f"DROP TABLE IF EXISTS {TABLE}")
        with connection.schema_editor() as se:
            se.create_model(Item)
        Item.objects.create(id=1, name="alpha", qty=5, price=9.5, active=True)
        Item.objects.create(id=2, name="beta", qty=2, price=3.25, active=False)
        Item.objects.create(id=3, name="gamma", qty=7, price=1.5, active=True)
        ids = list(Item.objects.filter(active=True).order_by("id").values_list("id", flat=True))
        assert ids == [1, 3], f"filter/order got {ids}"
        from django.db.models import Sum
        total = Item.objects.aggregate(t=Sum("qty"))["t"]
        assert int(total) == 14, f"sum(qty)={total}"
        got = Item.objects.get(pk=1)
        assert got.name == "alpha"
        Item.objects.filter(pk=1).update(qty=6, price=10.0)
        got.refresh_from_db()
        assert got.qty == 6 and abs(got.price - 10.0) < 1e-9, f"update got {got.qty}/{got.price}"
        # transaction rollback
        try:
            with transaction.atomic():
                Item.objects.create(id=99, name="temp", qty=1, price=0.0, active=True)
                raise RuntimeError("rollback")
        except RuntimeError:
            pass
        cnt = Item.objects.count()
        assert cnt == 3, f"rollback count={cnt}"
        Item.objects.filter(pk=2).delete()
        ids = list(Item.objects.order_by("id").values_list("id", flat=True))
        assert ids == [1, 3], f"after delete ids={ids}"
        connection.close()
        print("ORM_DJANGO_OK steps=7 schema=schema_editor")
        return 0
    except Exception as e:  # noqa: BLE001
        print(f"ORM_DJANGO_FAIL: {type(e).__name__}: {str(e)[:400]}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
