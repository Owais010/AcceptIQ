FROM oven/bun:1 AS builder

WORKDIR /app

COPY package.json bun.lock* ./
COPY frontend/package.json ./frontend/

WORKDIR /app/frontend
RUN bun install --frozen-lockfile || bun install

COPY frontend ./
RUN bun run build

FROM nginx:alpine

COPY --from=builder /app/backend/app/frontend /usr/share/nginx/html

RUN printf 'server {\n\
    listen 80;\n\
    server_name localhost;\n\
    location / {\n\
        root /usr/share/nginx/html;\n\
        index index.html index.htm;\n\
        try_files $uri $uri/ /index.html;\n\
    }\n\
    location /api/ {\n\
        proxy_pass http://backend:8000;\n\
        proxy_set_header Host $host;\n\
        proxy_set_header X-Real-IP $remote_addr;\n\
    }\n\
}\n' > /etc/nginx/conf.d/default.conf

EXPOSE 80

CMD ["nginx", "-g", "daemon off;"]
