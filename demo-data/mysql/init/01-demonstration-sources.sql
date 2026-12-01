CREATE DATABASE IF NOT EXISTS demo_crm CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS demo_erp CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;
CREATE DATABASE IF NOT EXISTS demo_hrms CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci;

CREATE TABLE demo_crm.accounts (
    account_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    account_name VARCHAR(160) NOT NULL,
    industry VARCHAR(100),
    region VARCHAR(80),
    created_at DATE NOT NULL
);
CREATE TABLE demo_crm.contacts (
    contact_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    account_id BIGINT NOT NULL,
    full_name VARCHAR(160) NOT NULL,
    email VARCHAR(200) NOT NULL UNIQUE,
    role_title VARCHAR(120),
    created_at DATE NOT NULL,
    CONSTRAINT fk_contacts_account FOREIGN KEY (account_id) REFERENCES demo_crm.accounts(account_id)
);
CREATE TABLE demo_crm.opportunities (
    opportunity_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    account_id BIGINT NOT NULL,
    opportunity_name VARCHAR(180) NOT NULL,
    stage VARCHAR(40) NOT NULL,
    estimated_value DECIMAL(14,2) NOT NULL,
    probability DECIMAL(5,4) NOT NULL,
    target_close_date DATE,
    CONSTRAINT fk_opportunities_account FOREIGN KEY (account_id) REFERENCES demo_crm.accounts(account_id)
);

INSERT INTO demo_crm.accounts (account_id, account_name, industry, region, created_at) VALUES
(1, 'Northwind Signal Works', 'Industrial design', 'North', '2024-02-12'),
(2, 'Cedar and Finch Labs', 'Research services', 'West', '2023-11-03'),
(3, 'Blue Peak Transit Group', 'Transportation', 'Central', '2024-06-21'),
(4, 'Juniper Harbor Foods', 'Food production', 'South', '2022-09-17');
INSERT INTO demo_crm.contacts (contact_id, account_id, full_name, email, role_title, created_at) VALUES
(1, 1, 'Avery Morgan', 'avery.morgan@example.test', 'Operations lead', '2024-02-13'),
(2, 1, 'Riley Chen', 'riley.chen@example.test', 'Finance partner', '2024-03-01'),
(3, 2, 'Jordan Patel', 'jordan.patel@example.test', 'Research director', '2023-11-05'),
(4, 3, 'Casey Rivera', 'casey.rivera@example.test', 'Program manager', '2024-06-25'),
(5, 4, 'Taylor Okafor', 'taylor.okafor@example.test', 'Supply planner', '2024-01-19');
INSERT INTO demo_crm.opportunities (opportunity_id, account_id, opportunity_name, stage, estimated_value, probability, target_close_date) VALUES
(1, 1, 'Prototype capacity planning', 'Qualified', 84000.00, 0.4500, '2026-11-30'),
(2, 2, 'Laboratory workflow review', 'Proposal', 126500.00, 0.7000, '2026-10-20'),
(3, 3, 'Fleet analytics pilot', 'Discovery', 212000.00, 0.2500, '2027-01-15'),
(4, 4, 'Cold-chain visibility', 'Negotiation', 97500.00, 0.8500, '2026-10-08'),
(5, 2, 'Data quality assessment', 'Closed won', 43800.00, 1.0000, '2026-04-12');

CREATE TABLE demo_crm.leads (
    lead_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    account_id BIGINT NULL,
    lead_source VARCHAR(80) NOT NULL,
    status VARCHAR(40) NOT NULL,
    created_at DATE NOT NULL,
    estimated_value DECIMAL(14,2),
    CONSTRAINT fk_leads_account FOREIGN KEY (account_id) REFERENCES demo_crm.accounts(account_id)
);
INSERT INTO demo_crm.leads (lead_id, account_id, lead_source, status, created_at, estimated_value) VALUES
(1, 1, 'Webinar', 'Qualified', '2026-01-12', 24000.00),
(2, 2, 'Referral', 'New', '2026-02-04', 18500.00),
(3, 3, 'Partner', 'Converted', '2026-03-17', 45000.00),
(4, 4, 'Website', 'Qualified', '2026-04-02', 31500.00),
(5, 1, 'Referral', 'Disqualified', '2026-05-19', 12000.00),
(6, 2, 'Webinar', 'New', '2026-06-11', 52000.00),
(7, 3, 'Website', 'Qualified', '2026-07-08', 28000.00),
(8, 4, 'Partner', 'Converted', '2026-08-23', 67000.00),
(9, 1, 'Website', 'New', '2026-09-03', 33000.00),
(10, 2, 'Referral', 'Qualified', '2026-09-20', 41000.00);

CREATE TABLE demo_erp.suppliers (
    supplier_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    supplier_name VARCHAR(160) NOT NULL,
    country_code CHAR(2) NOT NULL,
    rating DECIMAL(3,2) NOT NULL
);
CREATE TABLE demo_erp.inventory_items (
    item_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    item_code VARCHAR(50) NOT NULL UNIQUE,
    item_description VARCHAR(180) NOT NULL,
    unit_cost DECIMAL(12,2) NOT NULL,
    reorder_threshold INT NOT NULL,
    quantity_on_hand INT NOT NULL
);
CREATE TABLE demo_erp.purchase_orders (
    purchase_order_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    supplier_id BIGINT NOT NULL,
    order_date DATE NOT NULL,
    expected_date DATE,
    status VARCHAR(40) NOT NULL,
    CONSTRAINT fk_purchase_orders_supplier FOREIGN KEY (supplier_id) REFERENCES demo_erp.suppliers(supplier_id)
);
CREATE TABLE demo_erp.purchase_order_lines (
    line_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    purchase_order_id BIGINT NOT NULL,
    item_id BIGINT NOT NULL,
    quantity INT NOT NULL,
    unit_price DECIMAL(12,2) NOT NULL,
    CONSTRAINT fk_lines_order FOREIGN KEY (purchase_order_id) REFERENCES demo_erp.purchase_orders(purchase_order_id),
    CONSTRAINT fk_lines_item FOREIGN KEY (item_id) REFERENCES demo_erp.inventory_items(item_id)
);

INSERT INTO demo_erp.suppliers (supplier_id, supplier_name, country_code, rating) VALUES
(1, 'Meridian Components Cooperative', 'US', 4.60),
(2, 'Alpine Packaging House', 'CA', 4.20),
(3, 'Solstice Measurement Supply', 'GB', 4.80);
INSERT INTO demo_erp.inventory_items (item_id, item_code, item_description, unit_cost, reorder_threshold, quantity_on_hand) VALUES
(1, 'MC-204', 'Precision sensor assembly', 148.75, 24, 18),
(2, 'MC-318', 'Shielded connector set', 32.40, 60, 94),
(3, 'AP-091', 'Recyclable transit carton', 2.35, 500, 760),
(4, 'SM-440', 'Portable calibration unit', 682.00, 8, 5);
INSERT INTO demo_erp.purchase_orders (purchase_order_id, supplier_id, order_date, expected_date, status) VALUES
(1, 1, '2026-08-14', '2026-09-09', 'Received'),
(2, 2, '2026-09-02', '2026-10-04', 'In transit'),
(3, 3, '2026-09-11', '2026-10-15', 'Approved');
INSERT INTO demo_erp.purchase_order_lines (line_id, purchase_order_id, item_id, quantity, unit_price) VALUES
(1, 1, 1, 30, 145.00),
(2, 1, 2, 120, 31.80),
(3, 2, 3, 800, 2.20),
(4, 3, 4, 4, 670.00),
(5, 3, 1, 12, 148.75);

CREATE TABLE demo_erp.products (
    product_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    product_name VARCHAR(160) NOT NULL,
    product_category VARCHAR(100) NOT NULL,
    list_price DECIMAL(12,2) NOT NULL
);
CREATE TABLE demo_erp.sales_orders (
    sales_order_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    order_date DATE NOT NULL,
    region VARCHAR(80) NOT NULL,
    status VARCHAR(40) NOT NULL
);
CREATE TABLE demo_erp.sales_order_lines (
    sales_order_line_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    sales_order_id BIGINT NOT NULL,
    product_id BIGINT NOT NULL,
    quantity INT NOT NULL,
    unit_price DECIMAL(12,2) NOT NULL,
    line_total DECIMAL(14,2) GENERATED ALWAYS AS (quantity * unit_price) STORED,
    CONSTRAINT fk_sales_lines_order FOREIGN KEY (sales_order_id) REFERENCES demo_erp.sales_orders(sales_order_id),
    CONSTRAINT fk_sales_lines_product FOREIGN KEY (product_id) REFERENCES demo_erp.products(product_id)
);
INSERT INTO demo_erp.products (product_id, product_name, product_category, list_price) VALUES
(1, 'Portable spectrometer', 'Measurement', 1240.00),
(2, 'Thermal sensor array', 'Sensing', 385.00),
(3, 'Field calibration kit', 'Services', 215.00),
(4, 'Transit enclosure', 'Components', 88.00);
INSERT INTO demo_erp.sales_orders (sales_order_id, order_date, region, status) VALUES
(1, '2026-01-12', 'North', 'Shipped'),
(2, '2026-02-18', 'West', 'Shipped'),
(3, '2026-03-09', 'Central', 'Shipped'),
(4, '2026-04-23', 'South', 'Shipped'),
(5, '2026-05-05', 'North', 'Shipped'),
(6, '2026-06-16', 'West', 'Shipped'),
(7, '2026-07-21', 'Central', 'Shipped'),
(8, '2026-08-11', 'South', 'Shipped'),
(9, '2026-09-02', 'North', 'Shipped'),
(10, '2026-09-22', 'West', 'Processing');
INSERT INTO demo_erp.sales_order_lines (sales_order_line_id, sales_order_id, product_id, quantity, unit_price) VALUES
(1, 1, 1, 2, 1210.00), (2, 1, 2, 8, 370.00),
(3, 2, 3, 15, 205.00), (4, 2, 4, 40, 84.00),
(5, 3, 2, 12, 375.00), (6, 3, 1, 1, 1240.00),
(7, 4, 4, 65, 86.00), (8, 4, 3, 8, 215.00),
(9, 5, 1, 3, 1195.00), (10, 5, 2, 10, 385.00),
(11, 6, 3, 22, 198.00), (12, 6, 4, 30, 88.00),
(13, 7, 2, 16, 360.00), (14, 7, 1, 2, 1240.00),
(15, 8, 4, 52, 82.00), (16, 8, 3, 12, 210.00),
(17, 9, 1, 4, 1225.00), (18, 9, 2, 9, 380.00),
(19, 10, 3, 10, 215.00), (20, 10, 4, 25, 88.00);

CREATE TABLE demo_hrms.org_units (
    org_unit_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    unit_name VARCHAR(120) NOT NULL,
    cost_center VARCHAR(40) NOT NULL UNIQUE,
    location VARCHAR(100) NOT NULL
);
CREATE TABLE demo_hrms.workers (
    worker_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    org_unit_id BIGINT NOT NULL,
    manager_id BIGINT NULL,
    display_name VARCHAR(160) NOT NULL,
    work_email VARCHAR(200) NOT NULL UNIQUE,
    employment_type VARCHAR(40) NOT NULL,
    hire_date DATE NOT NULL,
    annual_compensation DECIMAL(12,2) NOT NULL,
    CONSTRAINT fk_workers_unit FOREIGN KEY (org_unit_id) REFERENCES demo_hrms.org_units(org_unit_id),
    CONSTRAINT fk_workers_manager FOREIGN KEY (manager_id) REFERENCES demo_hrms.workers(worker_id)
);
CREATE TABLE demo_hrms.absence_records (
    absence_id BIGINT PRIMARY KEY AUTO_INCREMENT,
    worker_id BIGINT NOT NULL,
    absence_type VARCHAR(60) NOT NULL,
    start_date DATE NOT NULL,
    end_date DATE NOT NULL,
    approval_state VARCHAR(40) NOT NULL,
    CONSTRAINT fk_absence_worker FOREIGN KEY (worker_id) REFERENCES demo_hrms.workers(worker_id)
);

INSERT INTO demo_hrms.org_units (org_unit_id, unit_name, cost_center, location) VALUES
(1, 'Platform Research', 'CC-410', 'North Campus'),
(2, 'Field Operations', 'CC-520', 'Riverside Office'),
(3, 'Shared Services', 'CC-630', 'Central Office');
INSERT INTO demo_hrms.workers (worker_id, org_unit_id, manager_id, display_name, work_email, employment_type, hire_date, annual_compensation) VALUES
(1, 1, NULL, 'Morgan Ellis', 'morgan.ellis@example.test', 'Full time', '2021-05-10', 118000.00),
(2, 1, 1, 'Jamie Park', 'jamie.park@example.test', 'Full time', '2023-02-06', 92500.00),
(3, 2, NULL, 'Drew Bennett', 'drew.bennett@example.test', 'Full time', '2020-10-19', 104000.00),
(4, 2, 3, 'Samira Ali', 'samira.ali@example.test', 'Part time', '2024-04-08', 48200.00),
(5, 3, NULL, 'Alex Kim', 'alex.kim@example.test', 'Contract', '2025-01-13', 76000.00);
INSERT INTO demo_hrms.absence_records (absence_id, worker_id, absence_type, start_date, end_date, approval_state) VALUES
(1, 2, 'Annual leave', '2026-07-06', '2026-07-10', 'Approved'),
(2, 4, 'Personal leave', '2026-08-17', '2026-08-17', 'Approved'),
(3, 1, 'Annual leave', '2026-10-12', '2026-10-16', 'Pending'),
(4, 3, 'Training', '2026-09-21', '2026-09-22', 'Approved');
