# Frontend: static build served by an unprivileged nginx that also proxies /api to the API.
# NOT BUILT OR RUN on the development machine (no container runtime). Build from the repository root.
FROM node:26-slim AS build
WORKDIR /src
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
# The data source is fixed at build time. API mode calls the API on the page's own origin.
ARG VITE_DATA_SOURCE=api
ARG VITE_API_BASE_URL=/api
ENV VITE_DATA_SOURCE=$VITE_DATA_SOURCE VITE_API_BASE_URL=$VITE_API_BASE_URL
RUN npm run build

FROM nginxinc/nginx-unprivileged:1.30-alpine AS web
COPY deploy/nginx/security-headers.conf /etc/nginx/medibridge-security-headers.conf
COPY deploy/nginx/default.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html
EXPOSE 8080
