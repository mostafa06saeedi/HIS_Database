"""
Module 7 - Inventory
Mirrors: storage, storage_transaction

storage.inventory is a running total kept in sync by
trg_storagetransaction_update_inventory (mirrored in Python on the SQLite
demo database). Non-drug items registered via sp_AddInventoryItem live in
`storage` too, but have no in/out history because
storage_transaction.drugID is required by the schema.
"""
from app.extensions import db

LOW_STOCK_THRESHOLD = 20


class Storage(db.Model):
    __tablename__ = "storage"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255))
    inventory = db.Column(db.Integer)
    type = db.Column(db.String(255))

    transactions = db.relationship("StorageTransaction", back_populates="storage")

    @property
    def level(self):
        if self.inventory is None:
            return "unknown"
        if self.inventory <= 0:
            return "empty"
        if self.inventory < LOW_STOCK_THRESHOLD:
            return "low"
        return "ok"


class StorageTransaction(db.Model):
    __tablename__ = "storage_transaction"
    __table_args__ = {"implicit_returning": False}  # trg_storagetransaction_update_inventory

    id = db.Column(db.Integer, primary_key=True)
    drugID = db.Column(db.Integer, db.ForeignKey("drug.id"))
    storageID = db.Column(db.Integer, db.ForeignKey("storage.id"))
    date = db.Column(db.Date)
    type = db.Column(db.String(255))   # 'IN' | 'OUT'
    quantity = db.Column(db.Integer)
    reason = db.Column(db.String(255))

    drug = db.relationship("Drug")
    storage = db.relationship("Storage", back_populates="transactions")
