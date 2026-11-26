-- Metrics layer. Created in every database at load time.
-- Every number the app shows is computed from these views or the base tables.

-- "Now" comes from the data, never from today's date.
CREATE OR REPLACE VIEW v_dates AS
SELECT
    (SELECT max(date) FROM orders)  AS as_of,
    (SELECT max(month) FROM sales)  AS last_closed_month,
    (SELECT min(month) FROM sales)  AS first_month;

CREATE OR REPLACE VIEW v_orders AS
SELECT
    o.order_id,
    o.date,
    CAST(date_trunc('month', o.date) AS DATE) AS month,
    CAST(date_trunc('week', o.date) AS DATE)  AS week,
    o.country,
    o.business_unit,
    o.product_line,
    o.industry,
    o.customer_id,
    c.name AS customer_name,
    c.installed_base,
    o.order_type,
    o.value,
    o.units,
    o.list_price,
    o.net_price,
    o.unit_cost,
    o.value - o.units * o.unit_cost AS margin,
    o.salesperson_id
FROM orders o
JOIN customers c USING (customer_id);

CREATE OR REPLACE VIEW v_sales AS
SELECT
    s.month,
    s.country,
    s.business_unit,
    s.product_line,
    s.industry,
    s.customer_id,
    c.name AS customer_name,
    c.installed_base,
    s.order_type,
    s.invoiced_value
FROM sales s
JOIN customers c USING (customer_id);

CREATE OR REPLACE VIEW v_quotes AS
SELECT
    q.quote_id,
    q.date,
    CAST(date_trunc('month', q.date) AS DATE) AS month,
    q.customer_id,
    c.name AS customer_name,
    c.installed_base,
    q.country,
    q.product_line,
    q.industry,
    q.order_type,
    q.value,
    q.outcome,
    q.loss_reason,
    q.days_to_follow_up,
    q.salesperson_id
FROM quotes q
JOIN customers c USING (customer_id);

CREATE OR REPLACE VIEW v_signals AS
SELECT
    g.signal_id,
    g.date,
    CAST(date_trunc('month', g.date) AS DATE) AS month,
    g.customer_id,
    c.name AS customer_name,
    g.industry,
    g.country,
    g.type,
    g.headline,
    g.est_value
FROM signals g
LEFT JOIN customers c USING (customer_id);

-- Plan is set by country and product line; sales are compared at that grain.
CREATE OR REPLACE VIEW v_sales_vs_plan AS
WITH s AS (
    SELECT month, country, product_line, sum(invoiced_value) AS sales
    FROM sales
    GROUP BY ALL
)
SELECT
    month,
    country,
    product_line,
    coalesce(s.sales, 0)                          AS sales,
    coalesce(p.plan_value, 0)                     AS plan,
    coalesce(s.sales, 0) - coalesce(p.plan_value, 0) AS variance
FROM s
FULL OUTER JOIN plan p USING (month, country, product_line)
WHERE month <= (SELECT last_closed_month FROM v_dates);
