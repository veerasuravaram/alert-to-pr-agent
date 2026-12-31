# Order statistics

Plain Java, without a build tool. `sh check.sh` compiles everything and runs the checks in `checks/`.

`GET /api/orders/average` gives the average amount in cents, rounded down. Cancelled orders don't count. Without any
orders that count, the average is 0.
