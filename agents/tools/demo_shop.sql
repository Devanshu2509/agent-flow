CREATE TABLE customers (id INTEGER PRIMARY KEY, email TEXT, plan TEXT, joined TEXT);
CREATE TABLE orders (
    id INTEGER PRIMARY KEY, customer_id INTEGER REFERENCES customers (id),
    item TEXT, amount_cents INTEGER, status TEXT, ordered TEXT
);
INSERT INTO customers VALUES
    (1, 'asha@example.com', 'pro', '2025-03-02'),
    (2, 'ben@example.com', 'free', '2025-07-19'),
    (3, 'chen@example.com', 'team', '2026-01-11'),
    (4, 'dara@example.com', 'pro', '2026-05-30');
INSERT INTO orders VALUES
    (101, 1, 'Pro plan, yearly', 19900, 'paid', '2026-03-02'),
    (102, 1, 'Extra seats', 4900, 'refunded', '2026-04-10'),
    (103, 3, 'Team plan, monthly', 5900, 'paid', '2026-10-11'),
    (104, 3, 'Team plan, monthly', 5900, 'paid', '2026-11-11'),
    (105, 3, 'Team plan, monthly', 5900, 'failed', '2026-12-11'),
    (106, 4, 'Pro plan, yearly', 19900, 'paid', '2026-05-30');
