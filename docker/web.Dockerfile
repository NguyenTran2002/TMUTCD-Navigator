# The web UI: the Vite build, served by nginx as a non-root user, with /api proxied to the API.
# Listens on $PORT (8080). API_URL is where /api goes (docker-compose.yml: http://api:8000).
#
# The build context is the repo root; only named paths are copied (never web/node_modules or
# web/dist from the host). Base images are pinned by exact tag and multi-platform digest. To bump
# one: docker buildx imagetools inspect <image>:<new tag>    (copy its Digest)

FROM node:26.15.0-alpine@sha256:df75aada7d777a1df91caffb68473c444bd6c9704280d878e6d66b4f638a58d3 AS build
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/index.html web/tsconfig.json web/vite.config.ts ./
COPY web/src ./src
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.31.7-alpine@sha256:b5047b9b76845eac124358373c6852377c52e4b05834a47647e955dd91cb8f1e
# The image renders templates with envsubst at startup, filling only variables that are set.
COPY docker/nginx.conf /etc/nginx/templates/default.conf.template
COPY --from=build /web/dist /usr/share/nginx/html
ENV PORT=8080 API_URL=http://api:8000
EXPOSE 8080
