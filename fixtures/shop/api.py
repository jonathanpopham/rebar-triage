"""Representative inventory API; fixture only, never executed by Rebar."""
import sqlite3


def reserve(product, quantity):
    db = sqlite3.connect("inventory.db")
    stock = db.execute("SELECT stock FROM inventory WHERE id = ?", (product,)).fetchone()[0]
    if stock >= quantity:
        db.execute("UPDATE inventory SET stock = ? WHERE id = ?", (stock - quantity, product))
        db.commit()
        return {"accepted": True}
    return {"accepted": False}


def availability(product):
    db = sqlite3.connect("inventory.db")
    return db.execute("SELECT stock FROM inventory WHERE id = ?", (product,)).fetchone()
