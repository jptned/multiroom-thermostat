# Local HA dev container

Container: `ha-multiroom-dev` (compose file: `dev/docker-compose.yml`), UI at http://localhost:8123.

## Login
- Username: `dev`
- Password: `devdevdev` (throwaway test value for this local container only)

## Getting a new access token
Access tokens expire. The refresh token is stored in `dev/.refresh_token` (git-ignored). To get a fresh access token:

```
curl -s -X POST http://localhost:8123/auth/token \
  -d grant_type=refresh_token \
  -d "refresh_token=$(cat dev/.refresh_token)" \
  -d client_id=http://localhost:8123/
```

The response JSON contains `access_token`. Use it as `Authorization: Bearer <access_token>` on `/api/...` calls.
