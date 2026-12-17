FROM node:26-alpine AS build
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
ARG VITE_API_URL
RUN test -n "$VITE_API_URL" || (echo "VITE_API_URL is required at build time" && exit 1)
RUN npm run build

FROM caddy:2-alpine
ARG VITE_API_URL
# The only foreign origin the page may contact (Content-Security-Policy).
ENV API_ORIGIN=$VITE_API_URL
COPY Caddyfile /etc/caddy/Caddyfile
COPY --from=build /app/dist /srv
