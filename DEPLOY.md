# Deploy with Docker (e.g. home server)

No access to your server from here; run these steps on the server (or copy the repo there and run).

## On the server

1. **Install Docker and Docker Compose** (if not already):
   - Linux: [Install Docker Engine](https://docs.docker.com/engine/install/) and [Compose V2](https://docs.docker.com/compose/install/).

2. **Clone the repo** (or copy it, e.g. via `rsync`/`scp` from your machine):
   ```bash
   git clone <your-repo-url> iol_trading && cd iol_trading
   ```

3. **Create `.env`** from the example and set required values:
   ```bash
   cp .env.example .env
   # Edit .env: set IOL_USERNAME, IOL_PASSWORD, DB_PASSWORD (and optionally DB_NAME, DB_USER)
   ```

4. **Start stack**:
   ```bash
   docker compose up -d
   ```

5. **Open the app** at `http://<server-ip>:8080` or `http://localhost:8080`. Frontend serves the SPA and proxies `/api` to the backend. (If port 80 was free, you can change `8080:80` to `80:80` in `docker-compose.yml`.)

## Optional: use existing PostgreSQL

If PostgreSQL already runs on the host (or elsewhere), do **not** start the `postgres` service and point the backend at that DB:

- In `.env`: set `DB_HOST` to the host that runs Postgres (from the backend container: use the host’s Docker gateway IP or `host.docker.internal` on Docker Desktop).
- In `docker-compose.yml`: remove or comment out the `postgres` service and the `depends_on` of `backend` on `postgres`; create the `trading` database and user on that server and use those credentials in `.env`.

## Useful commands

- Logs: `docker compose logs -f`
- Stop: `docker compose down`
- Rebuild after code changes: `docker compose up -d --build`

## Troubleshooting: "Site can't be reached" / ERR_ADDRESS_UNREACHABLE

If you can't open `http://<server-ip>:8080` from another device:

1. **Check the app on the server** (SSH in and run):
   ```bash
   curl -s -o /dev/null -w "%{http_code}\n" http://localhost:8080
   ```
   You should see `200`. If not, check `docker compose logs frontend`.

2. **Open port 8080 in the firewall** (on the server):
   - **ufw**: `sudo ufw allow 8080/tcp && sudo ufw status`
   - **firewalld**: `sudo firewall-cmd --add-port=8080/tcp --permanent && sudo firewall-cmd --reload`
   - Then try again from the other device.

3. **Confirm the port is listening on all interfaces**:
   ```bash
   ss -tlnp | grep 8080
   ```
   You should see `0.0.0.0:8080` (not only `127.0.0.1:8080`).
