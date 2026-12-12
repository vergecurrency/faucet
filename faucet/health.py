# SPDX-FileCopyrightText: 2026 Verge
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Container-only HTTP liveness probe."""

import http.client
import os

connection = http.client.HTTPConnection("127.0.0.1", int(os.environ.get("APP_PORT", "8080")), timeout=3)
try:
    connection.request("GET", "/api/health")
    with connection.getresponse() as response:
        raise SystemExit(0 if response.status == 200 else 1)
except (OSError, http.client.HTTPException):
    raise SystemExit(1) from None
finally:
    connection.close()
