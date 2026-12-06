# ToolLoop

**A self-hosted lending and repair desk for neighborhood tool libraries.** Members can browse equipment, request date-range loans, and report maintenance issues. A small gateway serves the UI while catalog, reservation, and repair services own separate SQLite databases.

**Owner and maintainer:** Pranav Rakesh Yewale. Initial implementation created with AI-assisted coding.

**GitHub:** [@pranavyewale25](https://github.com/pranavyewale25) · [Portfolio repository](https://github.com/pranavyewale25/portfolio).

## Start with Docker

Requires Docker Desktop with Compose.

```sh
docker compose up --build
```

Open [http://localhost:8080](http://localhost:8080). The example catalog is seeded automatically. Reservations reject past/invalid date ranges, unknown tools, and overlapping bookings. Repair tickets are tracked separately from lending status.

Data lives in named Docker volumes. Back them up before removing volumes. To reset the sample instance, run `docker compose down -v` (this permanently deletes its local database files).

## Architecture

| Service | Port | Owns | Internal endpoint |
|---|---:|---|---|
| Gateway | 8080 | Web interface and route forwarding | `/api/*` |
| Catalog | 8081 | Tool names, descriptions, condition, availability | `GET/POST /tools` |
| Reservations | 8082 | Date-range bookings and cancellations | `GET/POST /reservations` |
| Repairs | 8083 | Reported issues and repair status | `GET/POST /repairs` |

The reservation service checks the catalog and uses a SQLite transaction to prevent overlapping dates for the same tool. Each service has its own database file; services communicate over the Compose network. No external paid APIs are required.

## Scope and deployment

The starter is intended for a trusted community network. It has no login, role permissions, email delivery, or payment processing. Add identity and privacy controls before exposing it to the public internet or collecting real member details. The example member name is kept local in the demo database.

## Tests

```sh
python -m unittest discover -s tests -v
```

The integration test starts all four local HTTP services on temporary ports and checks reservation conflicts, repair state changes, and cancellation. Docker is not required for the test suite.

## License

MIT. Copyright (c) 2026 Pranav Rakesh Yewale. See [LICENSE](LICENSE).
