#!/bin/bash
set -e

echo "Waiting for SurrealDB to be ready..."

until curl -sf http://127.0.0.1:8000/health >/dev/null 2>&1; do
  echo "SurrealDB not ready yet... retrying in 2s"
  sleep 2
done

echo "SurrealDB is ready!"