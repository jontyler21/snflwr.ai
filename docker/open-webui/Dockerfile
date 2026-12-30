# Open WebUI for the home stack, with its chat database encrypted.
#
# This adds an encrypted database driver and an entrypoint that converts an existing
# database (snflwr_chat_db.py), keeps links from writing in the chat
# (plain_links.py), keeps children from adding files and from what the settings turn
# off (adults_add_files.py), turns what a child says into text here and keeps none of it
# (voice_input.py), uses the optional voice server while it is there (read_aloud.py), and
# lets a screen reader say the answers (for_everyone.py). Open WebUI is not changed
# otherwise.
#
# The version is chosen by OWU_IMAGE_TAG (docker-compose.home.yml), which the
# guarded upgrader raises. If a new version does not work with the driver, this
# build or the upgrader's smoke test fails and the previous version stays.
ARG OWU_IMAGE_TAG=v0.14.3
FROM ghcr.io/open-webui/open-webui:${OWU_IMAGE_TAG}

COPY requirements.txt /tmp/snflwr-requirements.txt
RUN pip install --no-cache-dir --no-deps --require-hashes -r /tmp/snflwr-requirements.txt \
    && rm /tmp/snflwr-requirements.txt

COPY snflwr_chat_db.py snflwr_chat_db.pth /tmp/snflwr/
RUN site="$(python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')" \
    && cp /tmp/snflwr/snflwr_chat_db.py /tmp/snflwr/snflwr_chat_db.pth "$site/" \
    && rm -r /tmp/snflwr \
    && python -c 'import sqlite3, aiosqlite, snflwr_chat_db; assert snflwr_chat_db.installed(); assert sqlite3.connect(":memory:").execute("PRAGMA cipher_version").fetchone()'

COPY plain_links.py /tmp/plain_links.py
RUN python /tmp/plain_links.py && rm /tmp/plain_links.py

COPY adults_add_files.py /snflwr/adults_add_files.py
RUN python /snflwr/adults_add_files.py

COPY voice_input.py /snflwr/voice_input.py
RUN python /snflwr/voice_input.py

COPY read_aloud.py /tmp/read_aloud.py
RUN python /tmp/read_aloud.py && rm /tmp/read_aloud.py

COPY for_everyone.py /snflwr/for_everyone.py
RUN python /snflwr/for_everyone.py

ENTRYPOINT ["python", "-m", "snflwr_chat_db", "run"]
CMD ["bash", "-c", "python /snflwr/adults_add_files.py && python /snflwr/voice_input.py && python /snflwr/for_everyone.py && exec bash start.sh"]
