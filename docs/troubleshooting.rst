Troubleshooting
===============

Videos are not streameable in Telegram app
-------------------------------------------
**Only some videos can be played on Telegram without downloading them first**. To stream your video in Telegram you must
convert it before uploading it. For example you can use ffmpeg to convert your video to mp4::

    $ ffmpeg -i input.mov -preset slow -codec:a libfdk_aac -b:a 128k \
             -codec:v libx264 -pix_fmt yuv420p -b:v 2500k -minrate 1500k \
             -maxrate 4000k -bufsize 5000k -vf scale=-1:720 output.mp4

You can see the :ref:`supported_file_types` reference for more information.

Database is locked
------------------
Telegram-upload is already running, or an old process **has locked the session** (``telegram-upload.session``). Only one
Telegram-upload session can be run at a time.

For concurrent runs, give each process its own Telegram session. Copy the configuration file, set a different
``session`` path inside each copy, and pass it with ``--config``. Sign in separately for each new session.

If you are sure that Telegram-upload is not running, search for the process that is blocking the file::

    fuser ~/.config/telegram-upload.session

As a last resort, you can restart your machine.

Telegram session errors
-----------------------
If Telegram reports a revoked session or an unregistered authorization key, set a new ``session`` path in your
configuration and sign in again. In Docker, put the new session under the mounted ``/config`` directory.

If you see ``Server replied with a wrong session ID``, Telethon discarded a response intended for a different
session. If transfers are affected, check for another process or machine sharing the session file and check your
proxy settings. See the `Telethon FAQ <https://docs.telethon.dev/en/stable/quick-references/faq.html#what-does-server-replied-with-a-wrong-session-id-mean>`_.

.. _troubleshooting_429_errors:

I am getting 429 errors during upload
-------------------------------------
Since version v0.7.0 Telegram-upload uploads several parts of the file in parallel. Become of this, the Telegram API
can become overloaded and return 429 errors. This is normal and you don't have to worry. If you are getting too many of
these errors, you can try to reduce the number of parallel uploads using the ``PARALLEL_UPLOAD_BLOCKS`` environment
variable. For example::

    $ PARALLEL_UPLOAD_BLOCKS=2 telegram-upload video.mkv

Or exporting the variable::

    $ export PARALLEL_UPLOAD_BLOCKS=2
    $ telegram-upload video.mkv

The **default value is 4**. Values above this value can increase the number of 429 errors. Telegram-upload in case of
an error will try to reconnect to the API before ``TELEGRAM_UPLOAD_MIN_RECONNECT_WAIT`` seconds. The default value is 2.
This value will be increased with each retry. Each retry will decrease the number of ``PARALLEL_UPLOAD_BLOCKS``. The
minimum of ``PARALLEL_UPLOAD_BLOCKS`` is one. Telegram-upload will retry connecting up to
``TELEGRAM_UPLOAD_MAX_RECONNECT_RETRIES`` times. The default value is 5. Each retry has a maximum wait time of
``TELEGRAM_UPLOAD_RECONNECT_TIMEOUT`` seconds before failing. All of these variables can be defined using environment
variables.

Read more about the parallel chunks in the :ref:`upload_benchmark` section.

Telegram-upload does not work! An error occurs when executing it
-----------------------------------------------------------------
Restore the project environment to the versions in the lockfile::

    $ uv sync --locked

Before asking for help, remember to find out if `the issue already exists <https://github.com/MovinVinusandha/telegram-upload-next/issues>`_. If you open a ticket remember to paste your system dependencies on the issue::

    $ uv pip freeze

Some problems may not be related to Telegram-upload. If possible, `Google before asking <https://google.com/>`_.

Telegram-upload is very slow uploading files!
---------------------------------------------
Telegram-upload since version v0.7.0 uploads several parts of the file in parallel. This can increase the upload speed
of the files. By default it uploads 4 parts of the file in parallel. You can change this value using the
``PARALLEL_UPLOAD_BLOCKS`` environment variable (read more about this in the :ref:`troubleshooting_429_errors` section).
Make sure you have updated Telegram-upload to the latest version and you have ``libssl`` installed on your system and
``cryptg`` installed on your Python environment.

Read more about the Telegram-upload speed in the :ref:`upload_benchmark` section.
