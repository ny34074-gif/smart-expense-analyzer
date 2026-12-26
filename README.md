# Smart Expense Analyzer
Analyse bank and UPI CSV statements with Python, Streamlit, Pandas and Plotly.
`sample_data.csv` is entirely fictional.

## Run locally (Python 3.10+)
    cd smart-expense-analyzer
    python -m venv .venv
    source .venv/bin/activate        # Windows: .venv\Scripts\activate
    pip install -r requirements.txt
    streamlit run app.py
Open http://localhost:8501, go to **Upload** and select **Load sample data**.

## Deploy to Streamlit Community Cloud
1. Create a GitHub repository.
2. Add `app.py`, `requirements.txt`, `sample_data.csv`, `README.md` and `.streamlit/config.toml`
   (keep the folder; it holds the theme, upload limit and telemetry setting):

       git init && git add . && git commit -m "Smart Expense Analyzer"
       git branch -M main
       git remote add origin https://github.com/YOUR-NAME/smart-expense-analyzer.git
       git push -u origin main
3. Sign in at https://share.streamlit.io with GitHub, choose to create an app, select the
   repository, branch `main` and file `app.py`, then deploy.

Never commit a real statement. On a hosted app, uploads travel to the hosting server.

## CSV format
    Date,Description,Debit,Credit
    02/12/2026,UPI/RENT TO DEMO LANDLORD,18000,
Also accepted: Narration or Particulars, Withdrawal and Deposit. Slash dates are day-first.
The header must be the first row. Maximum size 5 MB.

## How it decides
- **Duplicates:** rows identical in every column (ignoring case and outer spaces).
- **Categories:** keyword rules in `RULES` in `app.py`; you can override any transaction.
- **Recurring:** same merchant, amounts within about 15%, 3+ weekly, monthly, quarterly or yearly payments.
- **Possible anomalies:** at least ₹1,000, over 3 times the median and well outside the usual spread.
  Recurring payments are excluded. These are not fraud findings.

## Limits
- Data, category changes and budgets last only for the session (a page refresh clears them).
- Every credit counts as income, including refunds and transfers from your own accounts.
- One budget per category applies to each month. CSV only, no PDF or Excel. Amounts are shown in ₹.
