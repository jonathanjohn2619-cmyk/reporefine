"""Use legacy open-project behavior in pre-auth integration tests."""

import os

os.environ["REQUIRE_AUTH"] = "false"
