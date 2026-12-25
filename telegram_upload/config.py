import json
import os

import click

from telegram_upload.terminal import account_prompt, write

CONFIG_DIRECTORY = os.environ.get('TELEGRAM_UPLOAD_CONFIG_DIRECTORY', '~/.config')
CONFIG_FILE = os.path.expanduser('{}/telegram-upload.json'.format(CONFIG_DIRECTORY))
SESSION_FILE = os.path.expanduser('{}/telegram-upload'.format(CONFIG_DIRECTORY))


def prompt_config(config_file):
    os.makedirs(os.path.dirname(config_file), exist_ok=True)
    write('Create an app in API development tools at https://my.telegram.org.', style='account', err=True)
    api_id = click.prompt('Please Enter api_id', type=int, err=True)
    api_hash = account_prompt('Enter your api_hash', password=True)
    with open(config_file, 'w') as f:
        json.dump({'api_id': api_id, 'api_hash': api_hash}, f)
    return config_file


def default_config():
    if os.path.lexists(CONFIG_FILE):
        return CONFIG_FILE
    return prompt_config(CONFIG_FILE)


def load_config(config_file):
    with open(config_file) as f:
        return json.load(f)
