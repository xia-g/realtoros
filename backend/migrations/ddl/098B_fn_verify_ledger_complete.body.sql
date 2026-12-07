DECLARE
    v_tenant   uuid;
    v_visible  integer;
    v_foreign  integer;
    v_legs     integer;
    v_debit_n  integer;
    v_credit_n integer;
    v_debit    numeric(15, 2);
    v_credit   numeric(15, 2);
BEGIN
    -- 1. Context is an explicit check: app.require_tenant_id() returns NULL when
    --    no tenant GUC is bound; it does not raise by itself.
    v_tenant := app.require_tenant_id();
    IF v_tenant IS NULL THEN
        RAISE EXCEPTION
            'Ledger entry % cannot be verified without a tenant context',
            NEW.ledger_entry_id
            USING ERRCODE = '42501';
    END IF;

    -- 2. The entry must exist and be visible exactly once.
    SELECT count(*) INTO v_visible
      FROM app.ledger_entries
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    -- 3. One pass over the leg set: foreign legs, size, both sides, sums.
    SELECT count(*) FILTER (WHERE tenant_id <> NEW.tenant_id),
           count(*),
           count(*) FILTER (WHERE direction = 'DEBIT'),
           count(*) FILTER (WHERE direction = 'CREDIT'),
           coalesce(sum(amount) FILTER (WHERE direction = 'DEBIT'), 0),
           coalesce(sum(amount) FILTER (WHERE direction = 'CREDIT'), 0)
      INTO v_foreign, v_legs, v_debit_n, v_credit_n, v_debit, v_credit
      FROM app.posting_legs
     WHERE ledger_entry_id = NEW.ledger_entry_id;

    IF v_visible <> 1 THEN
        RAISE EXCEPTION
            'Ledger entry % is incomplete or not visible (% rows)',
            NEW.ledger_entry_id, v_visible
            USING ERRCODE = '23514';
    END IF;

    IF v_foreign > 0 THEN
        RAISE EXCEPTION
            'Ledger entry % has % posting leg(s) of another tenant',
            NEW.ledger_entry_id, v_foreign
            USING ERRCODE = '23514';
    END IF;

    IF v_legs < 2 THEN
        RAISE EXCEPTION
            'Ledger entry % has no complete leg set (% legs)',
            NEW.ledger_entry_id, v_legs
            USING ERRCODE = '23514';
    END IF;

    IF v_debit_n = 0 OR v_credit_n = 0 THEN
        RAISE EXCEPTION
            'Ledger entry % is missing a debit or a credit side',
            NEW.ledger_entry_id
            USING ERRCODE = '23514';
    END IF;

    IF v_debit <> v_credit OR v_debit = 0 THEN
        RAISE EXCEPTION 'Ledger entry % is unbalanced: debits % <> credits %',
            NEW.ledger_entry_id, v_debit, v_credit
            USING ERRCODE = '23514';
    END IF;

    RETURN NULL;
END
