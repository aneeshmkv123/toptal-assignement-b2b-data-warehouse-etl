FROM postgres:16

# old timezone names like Asia/Calcutta (sent by JDBC clients) live in tzdata-legacy on Debian 13
RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata-legacy \
    && rm -rf /var/lib/apt/lists/*
