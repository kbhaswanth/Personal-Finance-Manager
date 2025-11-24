# seed_data.py
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash
from config import Config
from models import Base, User, Account, Category, Transaction
from datetime import datetime

engine = create_engine(Config.SQLALCHEMY_DATABASE_URI)
Session = sessionmaker(bind=engine)
session = Session()

# create default categories if not present
if session.query(Category).count() == 0:
    defaults = [
        Category(name="Salary", type="income"),
        Category(name="Groceries", type="expense"),
        Category(name="Utilities", type="expense"),
        Category(name="Entertainment", type="expense"),
        Category(name="Investments", type="income"),
    ]
    session.add_all(defaults)
    session.commit()

# Add users with hashed password
users = [
    {"username": "john", "password": "123456"},
    {"username": "bhaswanth", "password": "bhas123"},
    {"username": "admin", "password": "admin@123"},
]

for u in users:
    if not session.query(User).filter_by(username=u["username"]).first():
        user = User(username=u["username"], password_hash=generate_password_hash(u["password"]))
        session.add(user)
session.commit()

# Add an account for john if none
john = session.query(User).filter_by(username="john").first()
if john and session.query(Account).filter_by(user_id=john.id).count() == 0:
    a = Account(name="Savings Account", currency="INR", balance=50000, user_id=john.id)
    session.add(a)
    session.commit()

# Add a sample transaction
acct = session.query(Account).filter_by(user_id=john.id).first()
cat = session.query(Category).filter_by(name="Salary").first()
if acct and cat:
    tx = Transaction(user_id=john.id, account_id=acct.id, category_id=cat.id,
                     amount=50000, type="income", description="Monthly salary", date=datetime(2025,1,1))
    session.add(tx)
    session.commit()

print("Seed data inserted.")
