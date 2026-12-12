# SPDX-FileCopyrightText: 2026 Verge
# SPDX-License-Identifier: AGPL-3.0-or-later


class Fault(Exception):
    def __init__(self, status, code, message, **details):
        super().__init__(message)
        self.status = status
        self.code = code
        self.details = details
