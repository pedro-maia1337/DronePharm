# Frontend DronePharm: compila o React (Vite) e serve os arquivos com nginx.
# Contexto de build: ./frontend (submódulo git)
FROM node:22-slim AS builder
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY . .
# Sem VITE_API_URL / VITE_WS_URL: o navegador usa a mesma origem e o nginx
# encaminha /api e /ws para a API. Nenhum token entra no bundle JavaScript.
RUN npm run build

FROM nginx:1.28-alpine
COPY --from=builder /app/dist /usr/share/nginx/html
EXPOSE 80
