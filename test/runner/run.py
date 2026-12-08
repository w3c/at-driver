#!/usr/bin/env python3

import argparse
import asyncio
from contextlib import asynccontextmanager
import functools
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

from websockets.asyncio.client import connect
from websockets.asyncio.server import serve

class Formatter(argparse.ArgumentDefaultsHelpFormatter, argparse.RawDescriptionHelpFormatter):
    pass

EXAMPLE_USAGE = '''examples:
    run.py --at-driver-host http://localhost:3131 test1.html
    run.py --at-driver-host reference-implementation test1.html test2.html
'''

async def atdriver_handle(webdriver_socket, client_websocket):
    raw_message = await client_websocket.recv()
    id = None

    try:
        message = json.loads(raw_message)
        id = message['id']
        method = message['method']
    except:
        response = {
          'id': id,
          'error': 'invalid argument',
          'message': ''
        }
        await client_websocket.send(json.dumps(response))
        return

    if method != 'session.new':
        response = {
          'id': id,
          'error': 'unknown command',
          'message': ''
        }
        await client_websocket.send(json.dumps(response))
        return

    await client_websocket.send(json.dumps({
        'id': id,
        'result': {
          'sessionId': str(uuid.uuid4()),
          'capabilities': {}
        }
    }))

@asynccontextmanager
async def atdriver(host, webdriver_socket):
    '''Reference implementation'''
    if host != 'reference-implementation':
        raise NotImplementedError('Only reference implementation is supported.')
    handle = functools.partial(atdriver_handle, webdriver_socket)
    async with serve(handle, 'localhost', 0) as server:
        name = None

        for socket in server.sockets:
            name = socket.getsockname()
            if len(name) == 2:
                uri = f'ws://{name[0]}:{name[1]}'
                break
        else:
            raise Exception('Could not infer the AT Driver server address')

        print(f'AT Driver now listening at {uri}...')

        async with connect(uri) as websocket:
            yield websocket

        server.close()

@asynccontextmanager
async def webdriver():
    firefox = shutil.which('firefox')
    profile_directory = tempfile.mkdtemp(prefix='at-driver-')
    process = subprocess.Popen(
        [firefox, '--remote-debugging-port', '0', '--profile', profile_directory],
        stderr=subprocess.PIPE,
        text=True
    )

    try:
        match = re.search(r'\bwss?://[^\s]+', process.stderr.readline())
        if not match:
            raise Exception('Could not infer WebSocket server host name')
        async with connect(f'{match[0]}/session') as websocket:
            yield websocket
    finally:
        process.kill()
        shutil.rmtree(profile_directory)

async def find_response(websocket, message_id):
    while True:
        response = json.loads(await websocket.recv())
        if response['id'] == message_id:
            return response

counter = 0
async def send(websocket, data):
    global counter
    message_id = counter
    counter += 1
    message = dict(id=message_id)
    message.update(data)
    task = asyncio.create_task(find_response(websocket, message_id))
    await websocket.send(json.dumps(message))
    return await task

def message(method, params):
    return {'method': method, 'params': params}

async def main(at_driver_host, tests):
    # TODO: implement test-running
    # 1. start webdriver
    # 2. create session
    # 3. for each test:
    #    1. navigate to test
    #    2. collect results
    # 4. close webdriver
    # 5. report results
    logger = logging.getLogger(__name__)
    logging.basicConfig(level=os.environ.get('LOGLEVEL', 'INFO').upper())

    async with webdriver() as webdriver_websocket:
        async with atdriver(at_driver_host, webdriver_websocket) as atdriver_websocket:
            logger.info('[WebDriver BiDi] Sending "session.new"...')
            response = await send(
                webdriver_websocket,
                message('session.new', {'capabilities': {}})
            )
            logger.info(f'[WebDriver BiDi] Response: {response}')

            logger.info('[AT Driver] Sending "session.new"...')
            response = await send(
                atdriver_websocket,
                message('session.new', {})
            )
            logger.info(f'[AT Driver] Response: {response}')

if __name__ == '__main__':
    parser = argparse.ArgumentParser(
        description=main.__doc__,
        formatter_class=Formatter,
        epilog=EXAMPLE_USAGE
    )
    parser.add_argument(
        '--at-driver-host',
        help='''
            the URL at which the AT Driver server under test is listening; use
            the value "reference-implementation" to run the tests against a
            reference implementation
        ''',
        required=True,
        type=str,
    )
    parser.add_argument(
        'tests',
        help='''
            the tests to run
        ''',
        nargs='+'
    )

    sys.exit(asyncio.run(main(**vars(parser.parse_args()))))
