SELECT
    m.name AS table_name,
    p.cid AS column_id,
    p.name AS column_name,
    p.type AS data_type,
    p."notnull" AS not_null,
    p.dflt_value AS default_value,
    p.pk AS primary_key
FROM sqlite_master AS m
JOIN pragma_table_info(m.name) AS p
WHERE m.type = 'table'
  AND m.name NOT LIKE 'sqlite_%'
ORDER BY m.name, p.cid;
