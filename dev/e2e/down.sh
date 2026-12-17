#!/bin/sh
docker rm -f ledpl-ha ledpl-mq >/dev/null 2>&1; docker network rm ledpl-net >/dev/null 2>&1; echo removed
