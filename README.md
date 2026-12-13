# Query Plan Analyzer/Visualizer

A tool to compare between different Query Execution Plans (QEP) from PostgreSQL and gemini. Visualise both plan trees, and calculate an overall difference score.

For the demo video, [click here!](https://drive.google.com/file/d/13TedcSvWIlc_VOvMBLjaWQOmkiiMVlKI/view?usp=drive_link)

---

## Pictures
### Login Page
<img width="523" height="522" alt="image" src="https://github.com/user-attachments/assets/03c98b1c-3308-4292-b052-c4e88254ed6e" />

### Query Plan Analyzer
<img width="1897" height="1015" alt="image" src="https://github.com/user-attachments/assets/8c644ed3-dfec-4075-9263-694ef1342235" />

---

## Prerequisites

- Python Package Manager uv (recommended) or Python 3.13+
- Database: PostgreSQL (port 5432) with `TPC-H` database setup.
- API Key: Google Gemini API Key

---

## Quick Setup

We use `uv` to guarantee exact Python 3.13 reproducibility across all operating systems.

```Powershell
uv --version

# If you do not have uv installed, you can install it via the following command:

powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

```Powershell
uv sync
uv run project.py
```

If you do not want to use `uv`, you can also use Python 3.13+ and install the dependencies via pip:

```Powershell
# If 'python' is not found, use 'py'
python -m venv .venv
# Windows: .venv\Scripts\activate | Mac/Linux: source .venv/bin/activate
pip install -r requirements.txt
python project.py
```

## AI_Integration

1. Create a `.env` file (copy from `.env.example`) and insert your Gemini API key:
   GEMINI_API_KEY=your_key_here

## Usage of interface

Fill up the 5 items in the login interface

1. PostgreSQL ip
2. Port Number  of PostgreSQL
3. Name of Database
4. Username within the Database
5. Password that you set for that user in the Database.

### Inside the Query Plan Dashboard

Choose the Database you want to create the query plans using the drop down.

Paste a valid SQL Query for that database an example would be

```SQL
SELECT
    c.c_name AS customer_name,
    n.n_name AS nation,
    COUNT(DISTINCT o.o_orderkey) AS total_orders,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS total_revenue
FROM customer c
JOIN orders o
    ON c.c_custkey = o.o_custkey
JOIN lineitem l
    ON o.o_orderkey = l.l_orderkey
JOIN nation n
    ON c.c_nationkey = n.n_nationkey
WHERE
    o.o_orderdate >= DATE '1995-01-01'
    AND o.o_orderdate < DATE '1996-01-01'
    AND l.l_discount BETWEEN 0.05 AND 0.07
    AND l.l_shipdate < DATE '1996-01-01'
GROUP BY
    c.c_custkey,
    c.c_name,
    n.n_name
HAVING
    SUM(l.l_extendedprice * (1 - l.l_discount)) > 100000
ORDER BY
    total_revenue DESC
LIMIT 10;
```

#### Get PostgreSQL Query Plan

Press the `Get PostgreSQL QEP` to get a visual of the Query Plan as a visual diagram tree.

Additionally, you can view the raw json output by pressing the `View Raw JSON Output`

#### Get AI Query Plan

Choose the Model you want to use, I would recommend using gemini-3.6-flash since usually it is available for usage compared to other models.

You can hover over the nodes to see extra details such as

1. Total Costs (if available)
2. Total Rows (if available)
3. Filter Condition (if available)
4. Output Columns (if available)
5. Join Type (if available)

Additionally, you can view the raw json output by pressing the `View Raw JSON Output`

### Plan Statistics and comparison

After getting both Query Plans and visualising them. You are able to set the weights to decide how important you want the different metrics to be.

You are able to compare between the tree depth, number of nodes, estimated total costs, estimated output rows, as well as compare between the different sequential scans and join node differences.
