-- static lookup data

INSERT INTO country (country_code, country_name) VALUES
    ('AR', 'Argentina'),
    ('BR', 'Brazil'),
    ('CL', 'Chile'),
    ('UY', 'Uruguay'),
    ('PY', 'Paraguay'),
    ('CO', 'Colombia'),
    ('MX', 'Mexico'),
    ('US', 'United States'),
    ('ES', 'Spain')
ON CONFLICT (country_code) DO NOTHING;

INSERT INTO product_category (category_name) VALUES
    ('Electronics'),
    ('Computers'),
    ('Home Appliances'),
    ('Furniture'),
    ('Office Supplies'),
    ('Tools'),
    ('Sports'),
    ('Toys'),
    ('Beauty'),
    ('Food & Beverages')
ON CONFLICT (category_name) DO NOTHING;
