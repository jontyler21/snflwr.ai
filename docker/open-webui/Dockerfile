# Open WebUI for the home stack, with its chat database encrypted.
#
# Open WebUI itself is not changed: this adds an encrypted database driver and
# an entrypoint that converts an existing database. See snflwr_chat_db.py.
#
# The version is chosen by OWU_IMAGE_TAG (docker-compose.home.yml), which the
# guarded upgrader raises. If a new version does not work with the driver, this
# build or the upgrader's smoke test fails and the previous version stays.
ARG OWU_IMAGE_TAG=v0.11.3
FROM ghcr.io/open-webui/open-webui:${OWU_IMAGE_TAG}

COPY requirements.txt /tmp/snflwr-requirements.txt
RUN pip install --no-cache-dir --no-deps --require-hashes -r /tmp/snflwr-requirements.txt \
    && rm /tmp/snflwr-requirements.txt

COPY snflwr_chat_db.py snflwr_chat_db.pth /tmp/snflwr/
RUN site="$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" \
    && cp /tmp/snflwr/snflwr_chat_db.py /tmp/snflwr/snflwr_chat_db.pth "$site/" \
    && rm -r /tmp/snflwr \
    && python -c 'import sqlite3, aiosqlite, snflwr_chat_db; assert snflwr_chat_db.installed(); assert sqlite3.connect(":memory:").execute("PRAGMA cipher_version").fetchone()'

ENTRYPOINT ["python", "-m", "snflwr_chat_db", "run"]
CMD ["bash", "start.sh"]
