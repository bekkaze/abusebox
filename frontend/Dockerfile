# Build the static site on the build machine's own platform: the output is
# plain HTML/JS/CSS, so it is the same for every target architecture.
# Pinned by digest; Dependabot keeps it current.
FROM --platform=$BUILDPLATFORM node:22.24.0-alpine@sha256:83d923b3c7447fd998cbada9d918d67f64efc7375a104f4ce681f0e8cd496400 AS build

WORKDIR /app
COPY package.json yarn.lock .yarnrc ./
COPY .yarn ./.yarn
RUN yarn install --frozen-lockfile --network-timeout 600000
COPY . .
RUN yarn build

# Serve it with nginx, which also proxies /api to the backend. No Node.js at runtime.
FROM nginx:1.30.9-alpine@sha256:83cc137be6094da4a311e2882a048eb15d463ff06250f4c05dd611d27468bdce

ENV BACKEND_URL=http://backend:8100
COPY nginx/default.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /app/dist /usr/share/nginx/html
EXPOSE 3000

# nginx carries no curl either; this is the one tool the image is guaranteed
# to have and it checks the same socket a browser would reach.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD nginx -t -q && wget -q -O /dev/null http://127.0.0.1:3000/ || exit 1
