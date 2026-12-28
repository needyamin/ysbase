from django.db import models


class Item(models.Model):
    id = models.BigIntegerField(primary_key=True)
    name = models.TextField()
    qty = models.IntegerField()
    price = models.FloatField(null=True)
    active = models.BooleanField()

    class Meta:
        app_label = "ormapp"
        db_table = "orm_items_django"
