============
Installation
============

Install from the fork
---------------------

The fork supports CPython 3.8 through 3.14. Python 3.14 is the default
for development.

Install `uv <https://docs.astral.sh/uv/getting-started/installation/>`_,
then clone the repository and sync dependencies::

    git clone https://github.com/MovinVinusandha/telegram-upload-next.git
    cd telegram-upload-next
    uv python install 3.14
    uv sync --locked
    uv run telegram-upload --help
    uv run telegram-download --help

Use ``uv sync --locked --no-dev`` for a runtime-only environment.
Pass ``--python VERSION`` to use another supported Python version.
Use ``uv build`` to create a wheel and source distribution locally.

Docker
------

The image uses Python 3.14 and includes FFmpeg. Build it locally and mount
directories for your files and configuration::

    docker build -t telegram-upload-next .
    mkdir -p config
    docker run --rm -it -u "$(id -u):$(id -g)" \
        -v "$PWD:/files" -v "$PWD/config:/config" \
        telegram-upload-next upload file_to_upload.txt

Use ``download`` for downloads. Both commands accept the same options as
their host equivalents. The mounted directories must be writable by the
container user.
