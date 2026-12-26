"""Smart Expense Analyzer: everything runs in the Streamlit session; no external API calls."""
import io
import re
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

NAVY, GREEN = "#0B1F3A", "#0E8A61"
# Order matters: the first matching rule wins.
RULES = {
    "Entertainment": "NETFLIX|SPOTIFY|HOTSTAR|BOOKMYSHOW|PRIME VIDEO|AMAZON PRIME|PVR|INOX|YOUTUBE",
    "Food": "SWIGGY|ZOMATO|DOMINOS|STARBUCKS|MCDONALDS|KFC|CAFE|RESTAURANT|BIGBASKET|BLINKIT|ZEPTO",
    "Travel": "UBER|OLA|RAPIDO|IRCTC|MAKEMYTRIP|INDIGO|METRO|PETROL|FUEL|FASTAG|REDBUS",
    "Shopping": "AMAZON|FLIPKART|MYNTRA|AJIO|MEESHO|NYKAA|CROMA|DMART",
    "Rent": "RENT|LANDLORD",
    "Bills": "ELECTRICITY|MSEDCL|AIRTEL|JIO|VODAFONE|BROADBAND|RECHARGE|WATER BILL|GAS BILL|INSURANCE",
    "Healthcare": "APOLLO|PHARMACY|PHARMEASY|HOSPITAL|CLINIC|MEDICAL|1MG",
    "Education": "SCHOOL|COLLEGE|UNIVERSITY|UDEMY|COURSERA|TUITION|BOOKSTORE",
}
CATEGORIES = ["Food", "Travel", "Shopping", "Bills", "Rent", "Healthcare", "Education", "Entertainment", "Other"]
ALIASES = {
    "date": ["date", "transaction date", "txn date", "value date"],
    "description": ["description", "narration", "particulars", "details", "remarks"],
    "debit": ["debit", "debit amount", "withdrawal", "withdrawal amt", "withdrawal amount"],
    "credit": ["credit", "credit amount", "deposit", "deposit amt", "deposit amount"],
}


def read_statement(data: bytes) -> pd.DataFrame:
    """Read CSV bytes as text and check the required columns."""
    if not data.strip():
        raise ValueError("The file is empty.")
    for encoding in ("utf-8-sig", "latin-1"):
        try:
            raw = pd.read_csv(io.BytesIO(data), dtype=str, encoding=encoding, keep_default_na=False, index_col=False)
            break
        except UnicodeDecodeError:
            continue
        except Exception as exc:
            raise ValueError(f"This is not a readable CSV file. Details: {exc}") from exc
    names = {re.sub(r"[^a-z ]", "", c.lower()).strip(): c for c in raw.columns}
    found = {key: next((names[a] for a in options if a in names), None) for key, options in ALIASES.items()}
    missing = [k for k, v in found.items() if v is None]
    if missing:
        raise ValueError(f"Missing column(s): {', '.join(missing)}. The first row must be the header: "
                         "Date, Description, Debit, Credit. Delete any bank details above it.")
    if raw.empty:
        raise ValueError("The file has a header but no transactions.")
    rename = {v: k for k, v in found.items()}
    return raw.rename(columns=rename)


def parse_amount(text: str):
    """Blank means 0. Returns None for anything that is not a non-negative number."""
    value = re.sub(r"₹|,|\s|INR|Rs\.?", "", str(text), flags=re.I)
    if value in ("", "-"):
        return 0.0
    return float(value) if re.fullmatch(r"\d+(\.\d+)?", value) else None


def parse_date(text: str):
    text = str(text).strip()
    iso = bool(re.match(r"\d{4}-\d{1,2}-\d{1,2}", text))
    # Slash and dash dates are read day-first (Indian bank format).
    date = pd.to_datetime(text, dayfirst=not iso, errors="coerce") if text else pd.NaT
    return date if pd.isna(date) else date.tz_localize(None).normalize()


def merchant_name(description: str) -> str:
    upper = description.upper()
    for pattern in RULES.values():
        match = re.search(rf"\b({pattern})\b", upper)
        if match and match.group(1) not in ("RENT", "LANDLORD", "CAFE", "SCHOOL", "COLLEGE", "CLINIC",
                                           "HOSPITAL", "PHARMACY", "MEDICAL", "RESTAURANT", "RECHARGE"):
            return match.group(1).title()
    skip = {"UPI", "POS", "NEFT", "IMPS", "RTGS", "ACH", "ATM", "DR", "CR", "P2M", "P2A"}
    for part in re.split(r"[/\-@|:*]", upper):
        words = [w for w in part.split() if w not in skip and not any(c.isdigit() for c in w)]
        if words:
            return " ".join(words).title()
    return "Unknown"


def categorise(description: str) -> str:
    for category, pattern in RULES.items():
        if re.search(rf"\b({pattern})\b", description.upper()):
            return category
    return "Other"


def clean_data(raw: pd.DataFrame, remove_duplicates: bool = True):
    """Return (clean transactions, notes, rejected rows). `raw` is never changed."""
    df = raw.copy()
    notes = []
    if remove_duplicates:
        keys = df.apply(lambda col: col.str.strip().str.upper())
        dupes = keys.duplicated()
        df = df[~dupes].copy()
        notes.append(f"{dupes.sum()} exact duplicate row(s) removed.")
    blank = df["description"].str.strip() == ""
    df.loc[blank, "description"] = "Unknown"
    notes.append(f"{blank.sum()} missing description(s) filled as 'Unknown'.")
    dates = df["date"].map(parse_date)
    debit, credit = df["debit"].map(parse_amount), df["credit"].map(parse_amount)
    reason = pd.Series("", index=df.index)
    reason[(debit.fillna(0) > 0) & (credit.fillna(0) > 0)] = "Both debit and credit filled"
    reason[(debit == 0) & (credit == 0)] = "No amount"
    reason[debit.isna() | credit.isna()] = "Invalid or negative amount"
    reason[dates.isna()] = "Missing or invalid date"
    rejected = raw.loc[reason[reason != ""].index].assign(reason=reason[reason != ""])
    good = reason == ""
    out = pd.DataFrame({
        "date": pd.to_datetime(dates[good]),
        "description": df.loc[good, "description"].str.strip(),
        "debit": debit[good].astype(float),
        "credit": credit[good].astype(float),
    })
    if out.empty:
        raise ValueError("No usable transactions. Check that dates look like 25/12/2026 and amounts are numbers.")
    out["merchant"] = out["description"].map(merchant_name)
    out["category"] = out["description"].map(categorise)
    out.loc[out["credit"] > 0, "category"] = "Income"
    notes.append(f"{len(rejected)} unusable row(s) skipped.")
    return out.sort_values("date"), notes, rejected


def find_recurring(df: pd.DataFrame) -> pd.DataFrame:
    """At least 3 payments, amounts within 15%, mostly regular gaps."""
    periods = {"Weekly": (6, 8), "Monthly": (26, 35), "Quarterly": (85, 97), "Yearly": (355, 375)}
    results = []
    for merchant, group in df[(df.debit > 0) & (df.merchant != "Unknown")].groupby("merchant"):
        clusters = []
        for index, amount in group.debit.sort_values().items():
            if clusters and amount <= group.debit[clusters[-1][0]] * 1.15:
                clusters[-1].append(index)
            else:
                clusters.append([index])
        for ids in clusters:
            part = group.loc[ids].sort_values("date")
            gaps = part.date.drop_duplicates().diff().dt.days.dropna()
            if len(gaps) < 2:
                continue
            for name, (low, high) in periods.items():
                if low <= gaps.median() <= high and gaps.between(low, high).mean() >= 0.75:
                    results.append({"Merchant": merchant, "Frequency": name, "Payments": len(part),
                                    "Typical amount (₹)": round(part.debit.median(), 2),
                                    "Last paid": part.date.max().date(),
                                    "Next expected": (part.date.max() + pd.Timedelta(days=round(gaps.median()))).date(),
                                    "ids": list(part.index)})
    return pd.DataFrame(results)


def find_anomalies(df: pd.DataFrame, recurring_ids=()) -> pd.DataFrame:
    """Flag debits far above the median of their category (or of all spending)."""
    expenses = df[df.debit > 0]
    flags = []
    if len(expenses) < 5:
        return pd.DataFrame(flags)
    for index, row in expenses.drop(index=list(recurring_ids), errors="ignore").iterrows():
        same = expenses[expenses.category == row.category].debit
        base, label = (same, f"{row.category} payments") if len(same) >= 5 else (expenses.debit, "all payments")
        median = base.median()
        spread = 1.4826 * (base - median).abs().median()
        if row.debit >= 1000 and row.debit > max(3 * median, median + 3.5 * spread):
            flags.append({"Date": row.date.date(), "Merchant": row.merchant, "Category": row.category,
                          "Amount (₹)": row.debit,
                          "Why it was flagged": f"{row.debit / median:.1f} times your median of ₹{median:,.0f} for {label}."})
    return pd.DataFrame(flags)


def money(value: float) -> str:
    return f"-₹{-value:,.0f}" if value < 0 else f"₹{value:,.0f}"


def chart(figure):
    figure.update_layout(margin=dict(l=0, r=0, t=40, b=0), font_color=NAVY, legend_title_text="")
    st.plotly_chart(figure)


def dashboard(df: pd.DataFrame, everything: pd.DataFrame):
    income, spent = df.credit.sum(), df.debit.sum()
    cols = st.columns(4)
    cols[0].metric("Total income", money(income), border=True)
    cols[1].metric("Total expenses", money(spent), border=True)
    cols[2].metric("Remaining balance", money(income - spent), border=True,
                   help="Income minus expenses for this period. This is not your bank account balance.")
    cols[3].metric("Total transactions", len(df), border=True)
    monthly = everything.groupby(everything.date.dt.strftime("%Y-%m"))[["credit", "debit"]].sum()
    monthly = monthly.rename(columns={"credit": "Income", "debit": "Expenses"}).rename_axis("Month").reset_index()
    figure = px.bar(monthly, x="Month", y=["Income", "Expenses"], barmode="group",
                    title="Monthly overview (all months)", color_discrete_sequence=[GREEN, NAVY])
    figure.update_xaxes(type="category")
    figure.update_yaxes(title="₹")
    chart(figure)
    expenses = df[df.debit > 0]
    if expenses.empty:
        st.info("No expenses in this period.")
        return
    left, right = st.columns(2)
    with left:
        chart(px.pie(expenses, names="category", values="debit", hole=0.55, title="Spending by category",
                     color_discrete_sequence=px.colors.qualitative.Safe))
    with right:
        top = expenses.groupby("merchant").debit.sum().nlargest(5).sort_values().reset_index()
        chart(px.bar(top, x="debit", y="merchant", orientation="h", title="Top 5 merchants",
                     labels={"debit": "₹", "merchant": ""}, color_discrete_sequence=[GREEN]))
    daily = expenses.groupby("date").debit.sum()
    daily = daily.reindex(pd.date_range(daily.index.min(), daily.index.max()), fill_value=0)
    chart(px.line(x=daily.index, y=daily.values, title="Daily spending",
                  labels={"x": "Date", "y": "₹"}, color_discrete_sequence=[NAVY]))


def transactions_page(df: pd.DataFrame, raw: pd.DataFrame, notes, rejected):
    st.success(" ".join(notes))
    if not rejected.empty:
        with st.expander("See skipped rows"):
            st.dataframe(rejected, hide_index=True)
    st.subheader("Cleaned transactions")
    st.caption("Change a value in the Category column, then select Save categories.")
    with st.form("categories"):
        edited = st.data_editor(
            df[["date", "description", "merchant", "debit", "credit", "category"]], hide_index=True,
            disabled=["date", "description", "merchant", "debit", "credit"],
            column_config={"date": st.column_config.DateColumn("date", format="DD MMM YYYY"),
                           "category": st.column_config.SelectboxColumn(
                               "category", options=CATEGORIES + ["Income"], required=True)})
        saved = st.form_submit_button("Save categories", type="primary")
    if saved:
        changed = edited.category[edited.category != df.category]
        st.session_state.overrides.update(changed.to_dict())
        st.session_state.flash = f"Saved {len(changed)} category change(s)."
        st.rerun()
    if "flash" in st.session_state:
        st.toast(st.session_state.pop("flash"))
    with st.expander("Original uploaded data (unchanged)"):
        st.dataframe(raw, hide_index=True)


def budgets_page(df: pd.DataFrame, month: str):
    st.subheader("Monthly category budgets")
    budgets = st.session_state.budgets
    with st.form("budgets"):
        cols = st.columns(3)
        values = {c: cols[i % 3].number_input(f"{c} (₹)", min_value=0.0, step=500.0, value=budgets.get(c, 0.0))
                  for i, c in enumerate(CATEGORIES)}
        if st.form_submit_button("Save budgets", type="primary"):
            budgets.update(values)
            st.success("Budgets saved for this session.")
    st.subheader(f"Usage in {month}")
    spent = df[df.date.dt.strftime("%Y-%m") == month].groupby("category").debit.sum()
    active = {c: limit for c, limit in budgets.items() if limit > 0}
    if not active:
        st.info("Enter a budget above (0 means no budget), then select Save budgets.")
    for category, limit in active.items():
        used = spent.get(category, 0.0)
        ratio = used / limit
        st.progress(min(ratio, 1.0), text=f"{category}: {money(used)} of {money(limit)} ({ratio:.0%})")
        if ratio > 1:
            st.error(f"{category} is over budget by {money(used - limit)}.")
        elif ratio >= 0.8:
            st.warning(f"{category} has used 80% or more of its budget.")


def clear_data():
    version = st.session_state.get("version", 0)
    st.session_state.clear()
    st.session_state.version = version + 1  # a new key empties the file uploader


def main():
    st.set_page_config(page_title="Smart Expense Analyzer", page_icon="📊", layout="wide")
    state = st.session_state
    for key, default in {"version": 0, "data": None, "overrides": {}, "budgets": {}}.items():
        state.setdefault(key, default)
    sample = (Path(__file__).parent / "sample_data.csv").read_bytes()

    with st.sidebar:
        st.title("Smart Expense Analyzer")
        page = st.radio("Go to", ["Upload", "Dashboard", "Transactions", "Recurring payments",
                                  "Unusual spending", "Budgets", "Privacy"])
        month_box = st.container()
        st.button("Clear my data", on_click=clear_data,
                  help="Removes the statement, category changes and budgets from this session.")

    st.header(page)
    if page == "Privacy":
        st.markdown(
            "- Your statement is held in the memory of this app session. The app code does not save it "
            "to disk or send it to any external API.\n"
            "- If you use a hosted copy (such as Streamlit Community Cloud), the file **is uploaded to that "
            "server**. Run the app on your own computer to keep it on your device.\n"
            "- Never enter bank passwords, UPI PINs, OTPs or login details. The app does not ask for them.\n"
            "- **Clear my data** resets the session. Closing the tab also ends it.")
        return
    if page == "Upload":
        upload = st.file_uploader("Upload a CSV statement", type="csv", key=f"file{state.version}")
        st.caption("Needed columns: Date, Description, Debit, Credit. Dates such as 05/12/2026 mean 5 December.")
        use_sample = st.button("Load sample data")
        st.download_button("Download sample CSV", sample, "sample_data.csv", "text/csv")
        data = sample if use_sample else upload.getvalue() if upload else None
        if data is not None and data != state.data:
            try:
                clean_data(read_statement(data))
                state.data, state.overrides = data, {}
            except ValueError as error:
                state.data, state.overrides = None, {}
                st.error(str(error))
        dedupe = st.checkbox("Remove exact duplicate rows", value=state.get("dedupe", True),
                             help="Turn off if you really made identical payments on the same day.")
        state.dedupe = dedupe
    if state.data is None:
        st.info("No statement loaded. Go to Upload, then add a CSV file or load the sample data.")
        return

    raw = read_statement(state.data)
    df, notes, rejected = clean_data(raw, state.get("dedupe", True))
    for index, category in state.overrides.items():
        if index in df.index:
            df.loc[index, "category"] = category
    months = sorted(df.date.dt.strftime("%Y-%m").unique(), reverse=True)
    month = month_box.selectbox("Month", ["All months"] + months)
    view = df if month == "All months" else df[df.date.dt.strftime("%Y-%m") == month]
    recurring = find_recurring(df)

    if page == "Upload":
        st.success(f"Loaded {len(df)} clean transactions. Open Dashboard to see your analysis.")
        st.dataframe(raw, hide_index=True)
    elif page == "Dashboard":
        dashboard(view, df)
    elif page == "Transactions":
        transactions_page(view, raw, notes, rejected)
    elif page == "Recurring payments":
        st.caption("Possible subscriptions and repeat payments, found across all months (3 or more needed).")
        if recurring.empty:
            st.info("No regular payments found. A statement covering 3 or more months works best.")
        else:
            st.dataframe(recurring.drop(columns="ids"), hide_index=True)
    elif page == "Unusual spending":
        st.warning("These are possible anomalies, not confirmed fraud. Check any payment you don't recognise with your bank.")
        ids = [i for row in recurring.get("ids", []) for i in row]
        flags = find_anomalies(df, ids)
        if not flags.empty and month != "All months":
            flags = flags[pd.to_datetime(flags.Date).dt.strftime("%Y-%m") == month]
        if flags.empty:
            st.info("Nothing unusual found for this period.")
        else:
            st.dataframe(flags, hide_index=True)
    else:
        budgets_page(df, months[0] if month == "All months" else month)


main()
