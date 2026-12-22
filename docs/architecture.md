# Задание 1. Архитектура и структура данных

## 1. Схема архитектуры

```mermaid
flowchart LR
    subgraph Sources["Источники данных"]
        OZ["Ozon Seller API"]
        WB["Wildberries API"]
        MAN["Ручной ввод:<br/>закупки, поступления"]
    end

    subgraph Integration["Слой интеграций"]
        ADO["Адаптер Ozon"]
        ADW["Адаптер WB"]
        SCH["Планировщик загрузок<br/>(окно 30-60 дней назад)"]
        LOG[("import_runs<br/>журнал загрузок")]
    end

    subgraph Core["Ядро: единые данные"]
        REF[("Справочники<br/>products, marketplaces,<br/>product_marketplace_ids")]
        RAW[("Первичные операции<br/>receipts, sales,<br/>returns, expenses")]
        FIFO["Движок FIFO<br/>пересчёт с даты изменения"]
        CALC[("Расчётный слой<br/>fifo_allocations,<br/>return_lots")]
        VIEW[["view fin_lines<br/>единая лента денег"]]
    end

    subgraph Modules["Модули (подключаются к ядру)"]
        REP["Управленческая аналитика<br/>(этот прототип)"]
        STOCK["Склад и закупки"]
        FIN["Финансы, ДДС"]
        AI["ИИ-ассистент:<br/>вопросы к отчётам на естественном языке"]
    end

    OZ --> ADO
    WB --> ADW
    SCH --> ADO & ADW
    ADO & ADW -->|"идемпотентный upsert<br/>по (площадка, внешний id)"| RAW
    ADO & ADW --> LOG
    MAN --> RAW
    REF --- RAW
    RAW --> FIFO --> CALC
    RAW & CALC --> VIEW
    VIEW --> REP & FIN & AI
    RAW --> STOCK
```

В прототипе всё это - один процесс FastAPI и один файл SQLite. В рабочей системе те же слои
переезжают на PostgreSQL, а загрузки и пересчёт уходят в фоновые задачи.

## 2. Сущности и связи

```mermaid
erDiagram
    marketplaces ||--o{ product_marketplace_ids : ""
    products     ||--o{ product_marketplace_ids : "разные id на площадках"
    products     ||--o{ receipts  : "партии закупки"
    products     ||--o{ sales     : ""
    marketplaces ||--o{ sales     : ""
    sales        ||--o{ returns   : "возврат по продаже"
    sales        ||--o{ expenses  : "комиссия, логистика, реклама"
    marketplaces ||--o{ expenses  : ""
    sales        ||--o{ fifo_allocations : "какие партии списаны"
    receipts     ||--o{ fifo_allocations : "lot_kind = receipt"
    returns      ||--o{ return_lots : "товар вернулся на склад"
    return_lots  ||--o{ fifo_allocations : "lot_kind = return"
    marketplaces ||--o{ import_runs : ""

    products {
        int id PK
        text sku UK "внутренний артикул"
        text name
    }
    marketplaces {
        int id PK
        text code UK "ozon, wb"
    }
    product_marketplace_ids {
        int product_id FK
        int marketplace_id FK
        text external_id "offer_id, sku, nmId"
    }
    receipts {
        int id PK
        text date "YYYY-MM-DD"
        int product_id FK
        int qty
        int unit_cost_kop "цена партии"
    }
    sales {
        int id PK
        text date "YYYY-MM-DD"
        int marketplace_id FK
        int product_id FK
        int qty
        int unit_price_kop
        text external_id "UK вместе с площадкой"
    }
    returns {
        int id PK
        text date "YYYY-MM-DD"
        int sale_id FK
        int qty
    }
    expenses {
        int id PK
        text date "YYYY-MM-DD"
        int marketplace_id FK
        int product_id FK "может быть пустым"
        int sale_id FK "может быть пустым"
        text type
        int amount_kop
    }
    fifo_allocations {
        int sale_id FK
        text lot_kind "receipt / return"
        int lot_id
        int qty
        int unit_cost_kop
    }
    return_lots {
        int return_id FK
        int product_id FK
        int qty
        int unit_cost_kop
    }
    import_runs {
        int marketplace_id FK
        date period_from
        date period_to
        int rows_received
        int rows_inserted
        int rows_updated
    }
```

Полное SQL-описание: [`app/schema.sql`](../app/schema.sql).

## 3. Как связаны поступления, товары, продажи и деньги

```mermaid
flowchart LR
    R1["Поступление 01.12<br/>Товар А: 1 шт × 800"] --> L1(("партия 1"))
    R2["Поступление 03.12<br/>Товар А: 3 шт × 1000"] --> L2(("партия 2"))
    L1 -->|"1 шт × 800"| S1["Продажа Ozon 05.12<br/>2 шт × 1500"]
    L2 -->|"1 шт × 1000"| S1
    L2 -->|"1 шт × 1000"| S2["Продажа WB 06.12<br/>1 шт × 1500"]
    L2 -.->|"остаток 1 шт × 1000"| ST["Остаток на складе"]
    E1["Расходы Ozon:<br/>комиссия 300, логистика 100,<br/>реклама 150"] --> S1
    S1 --> P1["Прибыль = 3000 − 1800 − 550 = 650"]
```

- **Товар** - одна запись в `products` (внутренний артикул). Идентификаторы площадок лежат в
  `product_marketplace_ids`: у одного товара свой `sku` на Ozon и свой `nmId` на WB.
  Адаптер интеграции по внешнему id находит наш товар; несопоставленный товар не теряется молча,
  загрузка падает с понятной ошибкой.
- **Поступление** - это партия со своей ценой. Партии и есть основа FIFO.
- **Продажа** ничего не знает о себестоимости. Её считает движок FIFO и пишет в
  `fifo_allocations`: из какой партии, сколько штук и по какой цене списано.
- **Возврат** ссылается на продажу. Товар возвращается на склад отдельной партией (`return_lots`)
  по той себестоимости, по которой он уходил, - иначе прибыль "поплывёт".
- **Расходы** привязаны к продаже, если площадка отдаёт их так (комиссия, логистика), либо к
  товару/площадке/дате (реклама, хранение, штрафы).
- **Отчёты** строятся из одной view `fin_lines`: каждая строка - событие с деньгами
  (продажа, возврат, расход) с колонками выручка / себестоимость / статьи расходов.
  Отчёт по товарам, по площадкам или по дням - это просто `GROUP BY`
  (пример: [`sql/report_pnl.sql`](../sql/report_pnl.sql)).

## 4. Обоснование решений

| Решение | Почему |
|---|---|
| Первичные данные отдельно от расчётных | Площадки меняют данные задним числом. Если хранить себестоимость "накопленным итогом", любая правка ломает всё после неё. Здесь расчётный слой можно в любой момент пересобрать из первичных данных - результат детерминирован. |
| FIFO как пересчёт, а не как триггеры | Проще проверить и протестировать: функция `rebuild()` берёт операции и выдаёт списания. В рабочей версии - пересчёт по товару с даты самого раннего изменения. |
| Изменение + пересчёт в одной транзакции | Если после изменения продажа "уходит в минус" по остатку, транзакция откатывается и показатели остаются корректными (тест `test_sale_without_stock_is_rejected_and_nothing_changes`). |
| Деньги в копейках (INTEGER) | Никаких ошибок округления float в финансовых суммах. |
| Уникальный ключ (площадка, внешний id) | Повторная загрузка того же периода не создаёт дублей, изменённые строки обновляются (`ON CONFLICT ... DO UPDATE`). |
| Единая view `fin_lines` | Новые типы денег (хранение, платная приёмка, штрафы, эквайринг) добавляются без переписывания отчётов. |
| SQLite в прототипе | Ноль настройки для проверяющего. SQL стандартный, переезд на PostgreSQL - замена драйвера и пары функций дат. |
| Интерфейс без сборки (HTML + JS) | Запускается одной командой, без Node.js. Для рабочей версии - React/Next.js. |

## 5. Интеграция с Ozon и Wildberries

1. **Адаптер на каждую площадку** (`app/importers.py`): переводит ответ API в единый формат
   `SaleRow` (внешний id операции, дата, внешний id товара, количество, цена, расходы).
   В прототипе адаптеры читают имитацию ответов: `data/mock_ozon_api.json`, `data/mock_wb_api.json`.
   В рабочей версии источники такие:
   - Ozon Seller API: `/v3/finance/transaction/list` (начисления и удержания),
     `/v2/posting/fbo/list` и `/v3/posting/fbs/list` (отправления);
   - Wildberries: отчёт о реализации `/api/v5/supplier/reportDetailByPeriod`
     (продажи, возвраты, комиссия, логистика, штрафы), статистика заказов и продаж, API рекламы.
2. **Планировщик** раз в N минут/часов забирает "скользящее окно" (например, последние 30-60 дней):
   площадки дописывают и правят операции задним числом, поэтому старый период перезагружается.
3. **Идемпотентная запись**: `INSERT ... ON CONFLICT (marketplace_id, external_id) DO UPDATE`.
4. **Журнал** `import_runs`: период, сколько строк пришло, сколько новых и изменённых.
   По нему видно пропуски и аномалии (см. ответы на задание 3).
5. **Пересчёт FIFO** запускается с даты самого раннего изменённого события.
6. Ключи API хранятся в секретах окружения, не в коде; лимиты запросов соблюдаются ретраями с паузой.

## 6. Как подключать новые модули без переделки основы

- **Ядро стабильно**: справочники + первичные операции + расчётный слой + `fin_lines`.
  Модуль читает ядро и пишет в свои таблицы, но не меняет чужие.
- **Новая площадка** (Яндекс Маркет, свой сайт): строка в `marketplaces` + адаптер к `SaleRow`.
  Отчёты подхватят её автоматически.
- **Новый тип расходов**: новое значение `expenses.type` (хранение, штрафы, платная приёмка).
- **Склад и закупки**: таблицы `suppliers`, `purchase_orders`, `warehouses`, `stock_moves`;
  поступление (`receipts`) становится результатом приёмки заказа поставщику.
- **Финансы / ДДС**: таблица `cash_flows` (выплаты площадок, оплаты поставщикам), сверка
  выплат площадок с начислениями из `fin_lines`.
- **ИИ-ассистент**: работает только через API отчётов (read-only), а не напрямую с БД:
  инструменты вида `get_pnl(period, group_by)`, `get_sale_detail(id)`. Так ассистент не может
  испортить данные и отвечает теми же цифрами, что видит руководитель.
- **События**: каждое изменение первичных данных можно публиковать в очередь
  (`sale.created`, `receipt.updated`), и модули реагируют на них, не зная друг о друге.
