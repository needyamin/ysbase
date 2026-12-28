// ORM matrix: GORM v2 + gorm.io/driver/postgres (pgx) against live YSBASE.
// AutoMigrate (GORM-generated DDL via information_schema), Create/First/Find,
// aggregate, Save/Updates, Transaction rollback and Delete.
package main

import (
	"fmt"
	"os"
	"strings"

	"gorm.io/driver/postgres"
	"gorm.io/gorm"
	"gorm.io/gorm/logger"
)

type Item struct {
	ID     int64    `gorm:"primaryKey;autoIncrement:false;column:id"`
	Name   string   `gorm:"column:name;not null"`
	Qty    int32    `gorm:"column:qty;not null"`
	Price  *float64 `gorm:"column:price"`
	Active bool     `gorm:"column:active;not null"`
}

func (Item) TableName() string { return "orm_items_gorm" }

func fail(msg string) {
	fmt.Println("ORM_GORM_FAIL: " + msg)
	os.Exit(1)
}

func must(err error, what string) {
	if err != nil {
		fail(what + ": " + err.Error())
	}
}

func assert(cond bool, msg string) {
	if !cond {
		fail(msg)
	}
}

func f64(p *float64) float64 {
	if p == nil {
		return 0
	}
	return *p
}

func main() {
	dsn := os.Args[1]
	db, err := gorm.Open(postgres.Open(dsn), &gorm.Config{Logger: logger.Default.LogMode(logger.Silent)})
	must(err, "open")
	must(db.Exec("DROP TABLE IF EXISTS orm_items_gorm").Error, "drop")
	must(db.AutoMigrate(&Item{}), "AutoMigrate")

	p1, p2, p3 := 9.5, 3.25, 1.5
	must(db.Create(&[]Item{
		{ID: 1, Name: "alpha", Qty: 5, Price: &p1, Active: true},
		{ID: 2, Name: "beta", Qty: 2, Price: &p2, Active: false},
		{ID: 3, Name: "gamma", Qty: 7, Price: &p3, Active: true},
	}).Error, "create")

	var rows []Item
	must(db.Where("active = ?", true).Order("id ASC").Find(&rows).Error, "find")
	assert(len(rows) == 2 && rows[0].ID == 1 && rows[1].ID == 3, "filter/order mismatch")

	var total int64
	must(db.Model(&Item{}).Select("COALESCE(SUM(qty),0)").Scan(&total).Error, "sum")
	assert(total == 14, fmt.Sprintf("sum(qty)=%d", total))

	var one Item
	must(db.First(&one, 1).Error, "first")
	assert(one.Name == "alpha", "first name mismatch")

	np := 10.0
	must(db.Model(&Item{}).Where("id = ?", 1).Updates(map[string]interface{}{"qty": 6, "price": &np}).Error, "update")
	var upd Item
	must(db.First(&upd, 1).Error, "reload")
	assert(upd.Qty == 6 && f64(upd.Price) == 10.0, fmt.Sprintf("update got %d/%v", upd.Qty, f64(upd.Price)))

	// transaction rollback
	err = db.Transaction(func(tx *gorm.DB) error {
		tp := 0.0
		if e := tx.Create(&Item{ID: 99, Name: "temp", Qty: 1, Price: &tp, Active: true}).Error; e != nil {
			return e
		}
		return fmt.Errorf("rollback")
	})
	assert(err != nil && strings.Contains(err.Error(), "rollback"), "transaction did not roll back")
	var cnt int64
	must(db.Model(&Item{}).Count(&cnt).Error, "count")
	assert(cnt == 3, fmt.Sprintf("rollback count=%d", cnt))

	must(db.Delete(&Item{}, 2).Error, "delete")
	var left []Item
	must(db.Order("id ASC").Find(&left).Error, "find after delete")
	assert(len(left) == 2 && left[0].ID == 1 && left[1].ID == 3, "after delete mismatch")

	sqlDB, _ := db.DB()
	_ = sqlDB.Close()
	fmt.Println("ORM_GORM_OK steps=7 schema=AutoMigrate")
}
