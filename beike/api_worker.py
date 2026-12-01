"""A private, cancellable API connection worker. Never log request data."""
import json
import sys
from .models import _send


def main():
    try:
        request = json.loads(sys.stdin.buffer.read())
        value = _send(request['config'], request['payload'], request['timeout'])
        response = {'ok': True, 'value': value}
    except ValueError as error:
        response = {'ok': False, 'error': str(error)}
    except Exception:
        response = {'ok': False, 'error': 'API 校对连接失败，当前结果未入库，请重试'}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False).encode('utf-8'))
    sys.stdout.buffer.flush()


if __name__ == '__main__':
    main()
