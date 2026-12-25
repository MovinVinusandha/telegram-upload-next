Send text messages
==================

.. click:: telegram_upload.cli.commands:message
   :prog: telegram-message
   :show-nested:

Each quoted argument is sent as a separate message. The default destination is Saved Messages, and the default format
is plain text. Use ``--to`` for a username, chat ID, international phone number (with a leading ``+``), or chat link.
Use ``--interactive`` without ``--to`` to choose a chat. Repeat ``--forward`` for each additional destination.

.. code-block:: console

    $ telegram-message 'First note' 'Second note'
    $ telegram-message --interactive --parse-mode markdown '**Hello**'
    $ telegram-message --to username --forward=-1001234567890 --parse-mode html '<b>Hello</b>'

The command stops with an error if a send or forward fails. Messages already sent or forwarded stay in their chats.
If you send text to a chat you use as a download queue, use ``telegram-download --history`` to scan past it.

Use ``--debug`` to include exception types and stack locations on stderr when a command fails.
