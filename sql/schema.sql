/*
    Prior authorization metrics database (Azure SQL Database).

    Safe to run more than once. Timestamps are stored in UTC as datetime2(0).
    Item names and categories live in pa.items only; the request rows keep the
    item code and join to the list.

    Run as the server's Microsoft Entra admin, or let the loader do it:
        python data/load_sql.py --server <server>.database.windows.net --database <db> --schema
*/

IF SCHEMA_ID(N'pa') IS NULL
    EXEC (N'CREATE SCHEMA pa AUTHORIZATION dbo;');
GO

IF OBJECT_ID(N'pa.items', N'U') IS NULL
BEGIN
    CREATE TABLE pa.items
    (
        item_code       varchar(20)    NOT NULL,
        code_system     varchar(20)    NOT NULL,
        item_name       nvarchar(200)  NOT NULL,
        category        nvarchar(100)  NOT NULL,
        effective_from  date           NOT NULL,
        effective_to    date           NULL,
        loaded_at       datetime2(0)   NOT NULL CONSTRAINT df_items_loaded_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT pk_items PRIMARY KEY CLUSTERED (item_code),
        CONSTRAINT ck_items_effective CHECK (effective_to IS NULL OR effective_to >= effective_from)
    );
END;
GO

IF OBJECT_ID(N'pa.requests', N'U') IS NULL
BEGIN
    CREATE TABLE pa.requests
    (
        request_id        varchar(40)    NOT NULL,
        item_code         varchar(20)    NOT NULL,
        request_type      varchar(10)    NOT NULL,
        submitted_at      datetime2(0)   NOT NULL,
        decided_at        datetime2(0)   NULL,
        initial_decision  varchar(10)    NULL,
        extended          bit            NOT NULL CONSTRAINT df_requests_extended DEFAULT (0),
        appealed          bit            NOT NULL CONSTRAINT df_requests_appealed DEFAULT (0),
        appeal_outcome    varchar(10)    NULL,
        member_id         varchar(40)    NULL,
        source_file       nvarchar(400)  NULL,
        loaded_at         datetime2(0)   NOT NULL CONSTRAINT df_requests_loaded_at DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT pk_requests PRIMARY KEY CLUSTERED (request_id),
        CONSTRAINT fk_requests_items FOREIGN KEY (item_code) REFERENCES pa.items (item_code),
        CONSTRAINT ck_requests_type CHECK (request_type IN ('standard', 'expedited')),
        CONSTRAINT ck_requests_decision CHECK (initial_decision IN ('approved', 'denied')),
        -- A determination has both a time and an outcome, or neither while pending.
        CONSTRAINT ck_requests_decided_pair CHECK (
            (decided_at IS NULL AND initial_decision IS NULL)
            OR (decided_at IS NOT NULL AND initial_decision IS NOT NULL)
        ),
        CONSTRAINT ck_requests_order CHECK (decided_at IS NULL OR decided_at >= submitted_at),
        CONSTRAINT ck_requests_appeal_outcome CHECK (appeal_outcome IN ('approved', 'upheld')),
        -- Only a denial can be appealed; an open appeal has no outcome yet.
        CONSTRAINT ck_requests_appeal CHECK (
            (appealed = 0 AND appeal_outcome IS NULL)
            OR (appealed = 1 AND initial_decision = 'denied')
        )
    );
END;
GO

-- The yearly report reads by receipt time (default) or by decision time.
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ix_requests_submitted_at' AND object_id = OBJECT_ID(N'pa.requests'))
    CREATE NONCLUSTERED INDEX ix_requests_submitted_at
        ON pa.requests (submitted_at)
        INCLUDE (item_code, request_type, decided_at, initial_decision, extended, appealed, appeal_outcome);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ix_requests_decided_at' AND object_id = OBJECT_ID(N'pa.requests'))
    CREATE NONCLUSTERED INDEX ix_requests_decided_at
        ON pa.requests (decided_at)
        INCLUDE (item_code, request_type, submitted_at, initial_decision, extended, appealed, appeal_outcome)
        WHERE decided_at IS NOT NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'ix_requests_item_code' AND object_id = OBJECT_ID(N'pa.requests'))
    CREATE NONCLUSTERED INDEX ix_requests_item_code ON pa.requests (item_code);
GO
