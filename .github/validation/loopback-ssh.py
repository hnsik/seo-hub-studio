"""Exercise both local HTTP clients over an isolated SSH direct-tcpip channel.
The SSH socket pair never listens on a network. The only TCP destination is the test gateway.
"""
from http.client import HTTPConnection, HTTPResponse
import json
from socket import socketpair, create_connection
from tempfile import TemporaryDirectory
from threading import Thread

import paramiko
from app import make_server


def verify(port, keys, project):
    endpoint = ('127.0.0.1', port)
    host_key = paramiko.RSAKey.generate(2048)
    user_key = paramiko.RSAKey.generate(2048)

    class LocalOnly(paramiko.ServerInterface):
        def check_auth_publickey(self, username, key):
            if username == 'test' and key == user_key:
                return paramiko.AUTH_SUCCESSFUL
            return paramiko.AUTH_FAILED

        def check_channel_direct_tcpip_request(self, chanid, origin, destination):
            if destination == endpoint:
                return paramiko.OPEN_SUCCEEDED
            return paramiko.OPEN_FAILED_ADMINISTRATIVELY_PROHIBITED

    left, right = socketpair()
    with paramiko.Transport(left) as server, paramiko.Transport(right) as client:
        server.add_server_key(host_key)
        worker = Thread(target=server.start_server,kwargs=dict(server=LocalOnly()),daemon=True)
        worker.start()
        client.connect(hostkey=host_key, username='test', pkey=user_key)
        worker.join(10)
        assert client.is_authenticated() and client.local_cipher not in ('none','')
        print('Authenticated encrypted SSH transport',client.local_cipher)

        def call(path, data, token=''):
            raw=json.dumps(data).encode()
            host=f'127.0.0.1:{port}'
            headers={'Host':host,'Content-Type':'application/json','X-Studio-Mobile':'1','Origin':'http://'+host}
            if token:
                headers['Authorization']='Bearer '+token
            with client.open_channel('direct-tcpip',endpoint,('127.0.0.1',12345),timeout=10) as channel:
                channel.settimeout(10)
                peer = server.accept(10)
                def serve():
                    with peer, create_connection(endpoint,timeout=10) as local:
                        peer.settimeout(10)
                        while block:=peer.recv(32768):
                            local.sendall(block)
                        while block:=local.recv(32768):
                            peer.sendall(block)
                        peer.shutdown_write()
                relay=Thread(target=serve,daemon=True)
                relay.start()
                connection=HTTPConnection(host,timeout=10)
                connection.sock=channel
                connection.request('POST',path,raw,headers)
                channel.shutdown_write()
                # HTTPConnection closes a non-persistent socket as soon as it gets the headers.
                # A Paramiko channel does not retain the socket via a makefile reference.
                response=HTTPResponse(channel)
                response.begin()
                body=json.loads(response.read())
                relay.join(10)
                return response.status,body
        code, login=call('/login',dict(key=keys['pair']))
        assert code==200
        code, data=call('/panel',dict(action='dashboard',project=project),login['session'])
        assert code==200 and data['project']['id']==project
        code, result=call('/mcp',dict(jsonrpc='2.0',id=1,method='tools/call',
                                      params=dict(name='list_projects',arguments={})),keys['key'])
        assert code==200 and json.loads(result['result']['content'][0]['text'])[0]['id']==project
        code,_=call('/panel',dict(action='dashboard',project=project),keys['key'])
        assert code==401
        print('Phone login and dashboard, MCP read and separation of credentials passed.')

with TemporaryDirectory() as folder,make_server(folder) as editor:
    selected=editor.store.list()[0]['id']
    access=editor.gateway.start(dict(channels=['mobile','mcp'],projects=[selected],confirmed=True))
    verify(access['port'],access,selected)
    editor.gateway.close()
    assert not editor.gateway.status()['active']
