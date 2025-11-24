from flask import Flask, render_template, request, redirect, url_for, flash, session as flask_session, send_file
from config import Config
from sqlalchemy import create_engine, func
from sqlalchemy.orm import sessionmaker
from models import Base, User, Account, Category, Transaction
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy.exc import OperationalError
from datetime import datetime
import io
import pandas as pd
import logging

# logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = Flask(__name__)
app.config.from_object(Config)
app.secret_key = app.config.get('SECRET_KEY') or Config.SECRET_KEY

# DB setup
engine = create_engine(app.config['SQLALCHEMY_DATABASE_URI'], future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, future=True)

# Ensure tables exist (safe to call)
try:
    Base.metadata.create_all(bind=engine)
except Exception as e:
    logger.warning("Could not auto-create tables at startup: %s", e)

# Test DB connect at startup (log but do not crash)
try:
    c = engine.connect()
    c.close()
    logger.info("DB connection successful.")
except Exception as e:
    logger.error("DB connection test failed: %s", e)

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def current_user(db):
    uid = flask_session.get("user_id")
    if not uid:
        return None
    return db.query(User).filter(User.id == uid).first()

@app.route("/")
def index():
    return render_template("index.html")

@app.route("/register", methods=["GET","POST"])
def register():
    db = next(get_db())
    if request.method == "POST":
        username = request.form["username"].strip()
        password = request.form["password"]
        if db.query(User).filter(User.username==username).first():
            flash("Username already exists", "danger")
            return redirect(url_for("register"))
        user = User(username=username, password_hash=generate_password_hash(password))
        db.add(user)
        db.commit()
        flash("Registered! Please login.", "success")
        return redirect(url_for("login"))
    return render_template("register.html")

@app.route("/login", methods=["GET","POST"])
def login():
    db = next(get_db())
    if request.method == "POST":
        username = request.form["username"]
        password = request.form["password"]
        try:
            user = db.query(User).filter(User.username==username).first()
        except OperationalError as oe:
            logger.exception("OperationalError during login: %s", oe)
            flash("Database connection failed. Check credentials or install 'cryptography' if using caching_sha2_password.", "danger")
            return render_template("login.html")
        except Exception as e:
            logger.exception("Unexpected error during login: %s", e)
            flash("Unexpected error. Check server logs.", "danger")
            return render_template("login.html")

        if user and check_password_hash(user.password_hash, password):
            flask_session["user_id"] = user.id
            flash("Logged in", "success")
            return redirect(url_for("dashboard"))
        flash("Invalid credentials", "danger")
    return render_template("login.html")

@app.route("/logout")
def logout():
    flask_session.pop("user_id", None)
    flash("Logged out", "info")
    return redirect(url_for("login"))

@app.route("/dashboard")
def dashboard():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))

    # ensure default categories exist (only create missing ones)
    defaults = [
        ("Salary", "income"),
        ("Groceries", "expense"),
        ("Utilities", "expense"),
        ("Entertainment", "expense"),
        ("Investments", "income"),
    ]
    created = False
    for name, t in defaults:
        if not db.query(Category).filter_by(name=name).first():
            db.add(Category(name=name, type=t))
            created = True
    if created:
        db.commit()

    # accounts & recent transactions
    accounts = db.query(Account).filter(Account.user_id==user.id).all()
    transactions = db.query(Transaction).filter(Transaction.user_id==user.id).order_by(Transaction.date.desc()).limit(50).all()

    # ---- Totals: use aggregates (fast) ----
    # total income
    income_sum = db.query(func.sum(Transaction.amount))\
                   .filter(Transaction.user_id==user.id, Transaction.type=='income')\
                   .scalar() or 0.0

    # total expense
    expense_sum = db.query(func.sum(Transaction.amount))\
                    .filter(Transaction.user_id==user.id, Transaction.type=='expense')\
                    .scalar() or 0.0

    # balance: prefer sum of account balances if accounts exist, else income - expense
    if accounts:
        balance = sum((acc.balance or 0.0) for acc in accounts)
    else:
        balance = float(income_sum) - float(expense_sum)

    # ---- Monthly summary via pandas (optional, safe) ----
    monthly = []
    try:
        q = db.query(Transaction).filter(Transaction.user_id==user.id)
        df = pd.read_sql(q.statement, con=engine) if q is not None else pd.DataFrame()
        if not df.empty:
            df['date'] = pd.to_datetime(df['date'])
            df['month'] = df['date'].dt.to_period('M')
            grouped = df.groupby(['month','type'])['amount'].sum().unstack(fill_value=0)
            monthly = grouped.reset_index().to_dict(orient='records')
    except Exception:
        logger.exception("pandas read_sql failed while building monthly summary; continuing without it.")
        monthly = []

    # category totals
    categories_map = {c.id: c.name for c in db.query(Category).all()}
    cat_totals = []
    try:
        if 'df' in locals() and not df.empty:
            cat_df = df.groupby('category_id')['amount'].sum().reset_index()
            for _, row in cat_df.iterrows():
                cat_totals.append({
                    "category": categories_map.get(int(row['category_id']), "Uncategorized"),
                    "amount": float(row['amount'])
                })
    except Exception:
        logger.exception("Failed computing category totals. Skipping.")
        cat_totals = []

    return render_template("dashboard.html",
                           user=user,
                           accounts=accounts,
                           transactions=transactions,
                           total_income=float(income_sum),
                           total_expense=float(expense_sum),
                           balance=float(balance),
                           monthly=monthly,
                           cat_totals=cat_totals)

@app.route("/accounts", methods=["GET","POST"])
def accounts():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        name = request.form["name"]
        balance = float(request.form.get("balance") or 0)
        acc = Account(name=name, currency="INR", balance=balance, user_id=user.id)
        db.add(acc); db.commit()
        flash("Account added", "success")
        return redirect(url_for("accounts"))
    accounts = db.query(Account).filter(Account.user_id==user.id).all()
    return render_template("accounts.html", accounts=accounts)

@app.route("/categories", methods=["GET","POST"])
def categories_view():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))
    if request.method == "POST":
        name = request.form["name"]
        type_ = request.form["type"]
        cat = Category(name=name, type=type_)
        db.add(cat); db.commit()
        flash("Category added", "success")
        return redirect(url_for("categories_view"))
    cats = db.query(Category).all()
    return render_template("categories.html", categories=cats)

@app.route("/transactions")
def transactions_view():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))
    txns = db.query(Transaction).filter(Transaction.user_id==user.id).order_by(Transaction.date.desc()).all()
    return render_template("transactions.html", transactions=txns)

@app.route("/transaction/add", methods=["GET","POST"])
def add_transaction():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))
    categories = db.query(Category).all()
    accounts = db.query(Account).filter(Account.user_id==user.id).all()
    if request.method == "POST":
        acct_id = int(request.form["account"])
        cat_id = int(request.form["category"]) if request.form.get("category") else None
        amount = float(request.form["amount"])
        desc = request.form.get("description", "")
        date = request.form.get("date")
        if date:
            try:
                date = datetime.strptime(date, "%Y-%m-%d")
            except:
                date = datetime.utcnow()
        else:
            date = datetime.utcnow()
        ttype = request.form.get("type")
        if not ttype:
            if cat_id:
                cat = db.get(Category, cat_id)
                ttype = cat.type if cat else "expense"
            else:
                ttype = "expense"
        tx = Transaction(user_id=user.id, account_id=acct_id, category_id=cat_id, amount=amount, type=ttype, description=desc, date=date)
        db.add(tx)
        acct = db.get(Account, acct_id)
        acct.balance += amount if ttype == "income" else -amount
        db.commit()
        flash("Transaction added", "success")
        return redirect(url_for("transactions_view"))
    return render_template("add_transaction.html", accounts=accounts, categories=categories)

@app.route("/export_csv")
def export_csv():
    db = next(get_db())
    user = current_user(db)
    if not user:
        return redirect(url_for("login"))
    q = db.query(Transaction).filter(Transaction.user_id==user.id).order_by(Transaction.date.desc())
    try:
        df = pd.read_sql(q.statement, con=engine)
    except Exception:
        flash("Export unavailable (read_sql failed).", "warning")
        return redirect(url_for("dashboard"))
    if df.empty:
        flash("No transactions to export", "info")
        return redirect(url_for("dashboard"))
    buf = io.StringIO()
    df.to_csv(buf, index=False)
    buf.seek(0)
    return send_file(io.BytesIO(buf.getvalue().encode()), mimetype="text/csv", as_attachment=True, download_name="transactions.csv")

if __name__ == "__main__":
    app.run(debug=True)
