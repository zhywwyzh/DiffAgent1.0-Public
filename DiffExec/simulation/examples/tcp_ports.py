"""Port selection and passive listener checks for local ROS simulation."""
from pathlib import Path

DEFAULT_MASTER_PORT = 11311
DEFAULT_TCP_PORT = 10000


def add_port_arguments(parser, *, master_port=DEFAULT_MASTER_PORT, tcp_port=DEFAULT_TCP_PORT):
    parser.add_argument('--master-port', type=int, default=master_port)
    parser.add_argument('--tcp-port', type=int, default=tcp_port)


def docker_port_args(args):
    return ['-e', f'ROS_MASTER_URI=http://127.0.0.1:{args.master_port}',
            '-e', f'TCP_PORT={args.tcp_port}']


def listening(port):
    # Connecting to ROS-TCP-Endpoint creates a client and can race Unity.
    for table in ('/proc/net/tcp', '/proc/net/tcp6'):
        path = Path(table)
        if not path.exists():
            continue
        for row in path.read_text().splitlines()[1:]:
            columns = row.split()
            if columns[3] == '0A' and int(columns[1].rsplit(':', 1)[1], 16) == port:
                return True
    return False
