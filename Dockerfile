#syntax=docker/dockerfile:1

FROM node:20.19.5-bookworm-slim as base
ARG PY_VERSION="3.11.0"

# setting the enviroment 
RUN apt-get update --fix-missing -y && \
    apt-get install cron -y && \
    apt-get install libxml2-dev -y && \
    apt-get install libxslt-dev -y 
    

# setting python and more 
RUN apt-get install python3-pip -y && \
    apt-get install dieharder -y && \
    apt-get install wget -y && \
    apt-get clean && \
    apt-get autoremove

# setup python
ENV HOME="/root"
WORKDIR ${HOME}
RUN apt-get install -y git libbz2-dev libncurses-dev  libreadline-dev libffi-dev libssl-dev
RUN git clone --depth=1 https://github.com/pyenv/pyenv.git .pyenv
ENV PYENV_ROOT="${HOME}/.pyenv"
ENV PATH="${PYENV_ROOT}/shims:${PYENV_ROOT}/bin:${PATH}"

RUN pyenv install $PY_VERSION
RUN pyenv global $PY_VERSION

# setup code
WORKDIR /usr/src/app
COPY . .
RUN python -m pip install .


VOLUME ["/usr/src/app/dumps"]

# development container
FROM base as dev
RUN apt-get -y install git
RUN pip install black
RUN pip install pylint


# production image
FROM base as prod

# ADD crontab /etc/cron.d
# RUN chmod 0644 /etc/cron.d/crontab
# RUN crontab /etc/cron.d/crontab
# RUN touch /var/log/cron.log
# && cron & tail -f /var/log/cron.log
HEALTHCHECK --interval=30s --timeout=10s --start-period=60s --retries=3 \
  CMD python healthcheck.py || exit 1
CMD python main.py 

# run test
FROM base as test

# jq: scripts/test_ci_issue_labels.py runs .github/scripts/create_ci_issue.sh
RUN apt-get update -y && apt-get install -y jq && apt-get clean

# playwrite
RUN npx -y playwright@1.53.0 install --with-deps
RUN python -m  playwright install  
RUN pip install -r requirements-dev.txt

RUN python -m pip install . ".[test]"
ENV PYTEST_WORKERS=2
CMD python -m pytest -vv -n ${PYTEST_WORKERS}


FROM base as lint
RUN pip install pylint mypy
CMD pylint $(git ls-files '*.py' ':!:docs/*') --disable=E0401,R0801,R0903,W0707,C0114,E1101,R0917 \
    && mypy il_supermarket_scarper