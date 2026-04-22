FROM alpine/git:latest AS static
RUN git clone --depth 1 https://github.com/casbin/static.git /static \
    && rm -rf /static/.git

FROM casbin/casdoor:latest
COPY --from=static /static/ /web/build/
