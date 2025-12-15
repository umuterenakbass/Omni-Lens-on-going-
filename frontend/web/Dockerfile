FROM node:20-alpine
WORKDIR /app

# Copy manifest and install deps
COPY frontend/web/package.json ./
RUN npm install

# Copy source
COPY frontend/web ./

ENV NEXT_TELEMETRY_DISABLED=1
ENV PORT=3000
EXPOSE 3000
CMD ["npm", "run", "dev"]
