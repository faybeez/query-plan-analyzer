-- intermediate 1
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

-- intermediate 2
SELECT
    n.n_name AS supplier_nation,
    p.p_brand AS product_brand,
    COUNT(DISTINCT s.s_suppkey) AS supplier_count,
    SUM(l.l_quantity) AS total_quantity,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS total_revenue
FROM supplier s
JOIN nation n
    ON s.s_nationkey = n.n_nationkey
JOIN lineitem l
    ON s.s_suppkey = l.l_suppkey
JOIN part p
    ON l.l_partkey = p.p_partkey
JOIN partsupp ps
    ON ps.ps_partkey = l.l_partkey
    AND ps.ps_suppkey = l.l_suppkey
WHERE
    l.l_shipdate >= DATE '1996-01-01'
    AND l.l_shipdate < DATE '1997-01-01'
    AND s.s_acctbal > 0
    AND p.p_retailprice > 500
    AND ps.ps_availqty > 100
GROUP BY
    n.n_name,
    p.p_brand
HAVING SUM(l.l_quantity) > 100
ORDER BY total_revenue DESC
LIMIT 15;

-- intermediate 3
SELECT
    r.r_name AS region_name,
    n.n_name AS nation_name,
    COUNT(DISTINCT c.c_custkey) AS active_customers,
    COUNT(DISTINCT o.o_orderkey) AS total_orders,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS total_revenue
FROM region r
JOIN nation n
    ON r.r_regionkey = n.n_regionkey
JOIN customer c
    ON n.n_nationkey = c.c_nationkey
JOIN orders o
    ON c.c_custkey = o.o_custkey
JOIN lineitem l
    ON o.o_orderkey = l.l_orderkey
WHERE
    o.o_orderdate >= DATE '1994-01-01'
    AND o.o_orderdate < DATE '1995-01-01'
    AND l.l_shipdate >= DATE '1994-01-01'
    AND l.l_shipdate < DATE '1995-01-01'
    AND c.c_acctbal > 0
GROUP BY
    r.r_name,
    n.n_name
HAVING COUNT(DISTINCT o.o_orderkey) >= 10
ORDER BY
    total_revenue DESC,
    active_customers DESC;

-- intermediate 4
SELECT
    o.o_orderkey,
    c.c_name AS customer_name,
    o.o_orderdate,
    COUNT(DISTINCT p.p_partkey) AS distinct_products,
    SUM(l.l_quantity) AS total_quantity,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS order_revenue
FROM customer c
JOIN orders o
    ON c.c_custkey = o.o_custkey
JOIN lineitem l
    ON o.o_orderkey = l.l_orderkey
JOIN part p
    ON l.l_partkey = p.p_partkey
WHERE
    o.o_orderdate >= DATE '1995-01-01'
    AND o.o_orderdate < DATE '1996-01-01'
    AND p.p_brand IN ('Brand#12', 'Brand#23')
    AND l.l_quantity > 10
    AND o.o_orderstatus <> 'F'
GROUP BY
    o.o_orderkey,
    c.c_name,
    o.o_orderdate
HAVING
    SUM(l.l_extendedprice * (1 - l.l_discount)) > 10000
ORDER BY
    order_revenue DESC
LIMIT 20;

-- intermediate 5

SELECT
    r.r_name AS region_name,
    n.n_name AS supplier_nation,
    COUNT(DISTINCT s.s_suppkey) AS active_suppliers,
    COUNT(DISTINCT o.o_orderkey) AS orders_served,
    ROUND(
        AVG(l.l_receiptdate - l.l_shipdate)::numeric,
        2
    ) AS avg_delivery_days,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS total_revenue
FROM region r
JOIN nation n
    ON r.r_regionkey = n.n_regionkey
JOIN supplier s
    ON n.n_nationkey = s.s_nationkey
JOIN lineitem l
    ON s.s_suppkey = l.l_suppkey
JOIN orders o
    ON l.l_orderkey = o.o_orderkey
WHERE
    l.l_shipdate >= DATE '1997-01-01'
    AND l.l_shipdate < DATE '1998-01-01'
    AND s.s_acctbal > 0
    AND l.l_receiptdate - l.l_shipdate BETWEEN 1 AND 30
    AND o.o_totalprice > 1000
GROUP BY
    r.r_name,
    n.n_name
HAVING COUNT(DISTINCT o.o_orderkey) >= 5
ORDER BY
    avg_delivery_days ASC,
    total_revenue DESC;

-- hard 1
SELECT
    cn.n_name AS customer_nation,
    sn.n_name AS supplier_nation,
    r.r_name AS customer_region,
    COUNT(DISTINCT o.o_orderkey) AS total_orders,
    COUNT(DISTINCT s.s_suppkey) AS supplier_count,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS trade_revenue
FROM customer c
JOIN orders o
    ON c.c_custkey = o.o_custkey
JOIN lineitem l
    ON o.o_orderkey = l.l_orderkey
JOIN supplier s
    ON l.l_suppkey = s.s_suppkey
JOIN nation cn
    ON c.c_nationkey = cn.n_nationkey
JOIN nation sn
    ON s.s_nationkey = sn.n_nationkey
JOIN region r
    ON cn.n_regionkey = r.r_regionkey
WHERE
    o.o_orderdate >= DATE '1995-01-01'
    AND o.o_orderdate < DATE '1997-01-01'
    AND c.c_nationkey <> s.s_nationkey
    AND l.l_discount BETWEEN 0.02 AND 0.08
    AND s.s_acctbal > 0
GROUP BY
    cn.n_name,
    sn.n_name,
    r.r_name
HAVING
    SUM(l.l_extendedprice * (1 - l.l_discount)) > 50000
ORDER BY
    trade_revenue DESC
LIMIT 20;

-- hard 2
SELECT
    r.r_name AS region_name,
    n.n_name AS nation_name,
    s.s_name AS supplier_name,
    p.p_brand AS product_brand,
    COUNT(DISTINCT o.o_orderkey) AS total_orders,
    SUM(l.l_quantity) AS units_sold,
    ROUND(
        SUM(
            l.l_extendedprice * (1 - l.l_discount)
            - ps.ps_supplycost * l.l_quantity
        )::numeric,
        2
    ) AS estimated_profit
FROM region r
JOIN nation n
    ON r.r_regionkey = n.n_regionkey
JOIN supplier s
    ON n.n_nationkey = s.s_nationkey
JOIN partsupp ps
    ON s.s_suppkey = ps.ps_suppkey
JOIN part p
    ON ps.ps_partkey = p.p_partkey
JOIN lineitem l
    ON l.l_partkey = ps.ps_partkey
    AND l.l_suppkey = ps.ps_suppkey
JOIN orders o
    ON l.l_orderkey = o.o_orderkey
WHERE
    l.l_shipdate >= DATE '1996-01-01'
    AND l.l_shipdate < DATE '1997-01-01'
    AND p.p_retailprice > 500
    AND ps.ps_availqty > 50
    AND s.s_acctbal > 0
    AND o.o_orderstatus <> 'O'
GROUP BY
    r.r_name,
    n.n_name,
    s.s_suppkey,
    s.s_name,
    p.p_brand
HAVING
    SUM(
        l.l_extendedprice * (1 - l.l_discount)
        - ps.ps_supplycost * l.l_quantity
    ) > 10000
ORDER BY
    estimated_profit DESC
LIMIT 25;

-- hard 3
SELECT
    c.c_custkey,
    c.c_name AS customer_name,
    COUNT(DISTINCT o.o_orderkey) AS total_orders,
    COUNT(DISTINCT s.s_suppkey) AS supplier_count,
    COUNT(DISTINCT p.p_partkey) AS product_count,
    ROUND(
        SUM(l.l_extendedprice * (1 - l.l_discount))::numeric,
        2
    ) AS total_revenue
FROM customer c
JOIN orders o
    ON c.c_custkey = o.o_custkey
JOIN lineitem l
    ON o.o_orderkey = l.l_orderkey
JOIN supplier s
    ON l.l_suppkey = s.s_suppkey
JOIN nation n
    ON s.s_nationkey = n.n_nationkey
JOIN region r
    ON n.n_regionkey = r.r_regionkey
JOIN part p
    ON l.l_partkey = p.p_partkey
JOIN partsupp ps
    ON ps.ps_partkey = l.l_partkey
    AND ps.ps_suppkey = l.l_suppkey
WHERE
    o.o_orderdate >= DATE '1995-01-01'
    AND o.o_orderdate < DATE '1996-01-01'
    AND r.r_name = 'ASIA'
    AND p.p_retailprice > 1000
    AND ps.ps_availqty > 100
    AND l.l_quantity >= 5
GROUP BY
    c.c_custkey,
    c.c_name
HAVING
    COUNT(DISTINCT o.o_orderkey) >= 3
    AND SUM(
        l.l_extendedprice * (1 - l.l_discount)
    ) > 50000
ORDER BY
    total_revenue DESC
LIMIT 20;