-- 123_property_attributes.sql — гибкие характеристики объекта и новые типы объектов.
--
-- Колонки в app.properties отвечают на вопросы, по которым ищут и сортируют:
-- адрес, кадастровый номер, площадь, этаж, тип, статус. Всё остальное, что
-- документ утверждает об объекте, в колонки не влезает: кадастровая стоимость и
-- обременения есть в выписке ЕГРН, состояние и отделка — в акте, а у транспорта
-- вообще нет ни кадастрового номера, ни площади (VIN, номер двигателя, ПТС).
--
-- Поэтому: типизированные колонки остаются для фильтров, а остальное живёт в
-- jsonb-мешке `attributes`. Реестр допустимых атрибутов — в коде
-- (backend/core/property_attributes.py): новый атрибут добавляется строкой в
-- реестр, без миграции. GIN-индекс позволяет искать по мешку, когда понадобится.
--
-- Типы объектов расширяются: транспорт и оборудование. Кадастровый номер и
-- площадь у них NULL — ограничение ck_properties_identified это уже допускает.

BEGIN;

ALTER TABLE app.properties
    ADD COLUMN IF NOT EXISTS attributes jsonb NOT NULL DEFAULT '{}'::jsonb;

COMMENT ON COLUMN app.properties.attributes IS
    'Характеристики объекта, не вынесенные в колонки: кадастровая стоимость, '
    'обременения, назначение, реквизиты права, для транспорта — VIN и ПТС. '
    'Допустимые ключи — backend/core/property_attributes.py';

CREATE INDEX IF NOT EXISTS ix_properties_attributes
    ON app.properties USING gin (attributes);

-- Новые типы объектов. Старое ограничение снимаем и ставим расширенное.
ALTER TABLE app.properties DROP CONSTRAINT IF EXISTS ck_properties_type;
ALTER TABLE app.properties
    ADD CONSTRAINT ck_properties_type CHECK (
        property_type IN (
            'APARTMENT', 'ROOM', 'HOUSE', 'LAND', 'COMMERCIAL', 'PARKING',
            'VEHICLE', 'EQUIPMENT', 'UNKNOWN'
        )
    );

COMMIT;