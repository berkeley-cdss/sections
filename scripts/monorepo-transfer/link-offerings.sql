-- Before migrations: 0001_baseline skips when offerings exists (as on staging, where
-- db.create_all() made it), and 0005_staff_url gives linked 61A offerings their link.
-- Canvas IDs and names from staging-cdss-web-apps-2 (real bCourses), 2026-12-07.
CREATE TABLE offerings (
  id serial PRIMARY KEY, canvas_id integer NOT NULL, key varchar(255) NOT NULL UNIQUE,
  name varchar(255) NOT NULL, code varchar(255), start_at varchar(255));
CREATE UNIQUE INDEX ix_offerings_canvas_id ON offerings (canvas_id);
INSERT INTO offerings (canvas_id, key, name) VALUES
  (1558076, 'cs10', 'CS 10'),
  (1558200, 'cs169', 'CS 169'),
  (1556877, 'cs61a', 'CS 61A Fall 2026'),
  (1557934, 'cs61b', 'CS 61B'),
  (1558187, 'cs61c', 'CS61C Fa26'),
  (1557634, 'cs70', 'CS 70'),
  (1557897, 'cs88', 'CS 88'),
  (1557790, 'data100', 'Principles & Techniques of Data Science (Fall 2026)'),
  (1557859, 'data8', 'Foundations of Data Science (Fall 2026)'),
  (1558705, 'data89', 'Data 89');
