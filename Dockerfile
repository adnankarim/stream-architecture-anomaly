FROM node:22-bookworm-slim AS frontend-build

WORKDIR /app

COPY package*.json ./
RUN npm ci

COPY next.config.mjs styles.css ./
COPY app ./app
COPY src ./src
RUN npm run build

FROM node:22-bookworm-slim

WORKDIR /app

COPY --from=frontend-build /app/.next/standalone ./
COPY --from=frontend-build /app/.next/static ./.next/static

ENV NODE_ENV=production
ENV HOSTNAME=0.0.0.0
ENV PORT=8001

EXPOSE 8001

CMD ["node", "server.js"]
