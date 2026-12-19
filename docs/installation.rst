============
Installation
============

Install from the fork
---------------------

Install `uv <https://docs.astral.sh/uv/getting-started/installation/>`_,
then clone the repository and sync dependencies::

    git clone https://github.com/MovinVinusandha/telegram-upload-next.git
    cd telegram-upload-next
    uv sync --locked --python 3.11
    uv run telegram-upload --help
    uv run telegram-download --help

Use ``uv sync --locked --no-dev --python 3.11`` for a runtime-only environment.
Use ``uv build`` to create a wheel and source distribution locally.

Docker
------

Build the image locally and mount directories for your files and configuration::

    docker build -t telegram-upload-next .
    mkdir -p config
    docker run --rm -it -u "$(id -u):$(id -g)" \
        -v "$PWD:/files" -v "$PWD/config:/config" \
        telegram-upload-next upload file_to_upload.txt

Use ``download`` for downloads. Both commands accept the same options as
their host equivalents. The mounted directories must be writable by the
container user.
