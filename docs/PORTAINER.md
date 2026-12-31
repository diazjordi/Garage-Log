# Deploying GarageLog with Portainer

Two stack files live in the repo root. Both keep your data in a named volume (`garagelog-data`),
so updating or recreating the stack never touches it.

## Option A: build from your Git repository (no registry needed)

1. Push this repo to a Git server Portainer can reach (GitHub, Gitea, GitLab, and so on).
2. In Portainer: **Stacks > Add stack > Repository**.
3. Enter the repository URL and branch, add credentials if the repo is private, and set
   **Compose path** to `docker-compose.portainer.yml`.
4. Optionally add environment variables (table below), then **Deploy the stack**.
   Portainer builds the image from the Dockerfile and starts the container.
5. To update: push your changes, then open the stack and choose **Pull and redeploy**
   (or enable the stack's automatic updates / webhook). If code changes don't seem to apply,
   enable the option to re-build the image when redeploying.

## Option B: run a prebuilt image

1. Get an image onto the server, either by
   - pushing to a registry (the included GitHub workflow publishes to `ghcr.io`; add the registry
     under **Registries** in Portainer if the package is private), or
   - building locally, running `docker save garagelog | gzip > garagelog-image.tar.gz`, and
     importing the file in Portainer under **Images > Import**.
2. **Stacks > Add stack > Web editor**, paste the contents of `portainer-stack-image.yml`.
3. Set `GARAGELOG_IMAGE` in the stack's environment variables if the image is not named
   `garagelog:latest`, then **Deploy the stack**.
4. To update: push or import the new image, then use **Update the stack** with
   **Re-pull image and redeploy** enabled.

Open `http://<server>:8000` (change the port with `HTTP_PORT`).

## Environment variables (all optional)

| Variable | Default | Purpose |
|---|---|---|
| `HTTP_PORT` | `8000` | Port published on the server |
| `GARAGELOG_IMAGE` | `garagelog:latest` | Image to run (option B only) |
| `DISTANCE_UNIT` / `VOLUME_UNIT` | `mi` / `gal` | Display labels only |
| `CURRENCY_SYMBOL` | `$` | Display label only |
| `MAX_UPLOAD_MB` | `500` | Largest manual upload accepted |
| `NTFY_URL` | empty | Topic URL for due-item notifications |
| `NOTIFY_INTERVAL_HOURS` | `24` | How often to check and notify |

## Backing up the named volume

Compose and Portainer prefix volume names with the stack name (for example `garagelog_garagelog-data`).
Read the real name from the running container, then back it up (stop the container first for a consistent copy):

    VOL=$(docker inspect garagelog --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Name}}{{end}}{{end}}')
    docker stop garagelog
    docker run --rm -v "$VOL":/data:ro -v "$PWD:/backup" alpine \
      tar czf /backup/garagelog-data-$(date +%F).tgz -C /data .
    docker start garagelog

The in-app **Data** page also downloads a database-only backup. To use a host folder instead of a
named volume, replace the volume line in the stack with an absolute path that already exists on the
server, such as `/srv/garagelog/data:/data`.

There is no login yet, so keep the port on your LAN or VPN, or put a reverse proxy with
authentication in front of it.
