"""free_ports.py refuses a port read from a dropped listener."""
import unittest
from io import StringIO
from unittest.mock import patch

import free_ports


class FreePorts(unittest.TestCase):
    def test_a_port_from_a_dropped_listener_is_refused(self):
        text = 'let port = std::net::TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();\n'
        self.assertEqual(len(free_ports.problems("a.rs", text)), 1)

    def test_a_tuple_address_is_refused_too(self):
        text = 'let p = TcpListener::bind(("127.0.0.1", 0)).unwrap().local_addr().unwrap().port();\n'
        self.assertEqual(len(free_ports.problems("a.rs", text)), 1)

    def test_a_question_mark_or_expect_chain_is_refused(self):
        for text in ('let p = TcpListener::bind("127.0.0.1:0")?.local_addr()?.port();\n',
                     'let p = TcpListener::bind("[::1]:0").expect("bind").local_addr().unwrap().port();\n'):
            self.assertEqual(len(free_ports.problems("a.rs", text)), 1, text)

    def test_a_kept_listener_passes(self):
        text = ('let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n'
                'let port = listener.local_addr().unwrap().port();\n')
        self.assertEqual(free_ports.problems("a.rs", text), [])

    def test_no_comment_excuses_a_probe_for_a_closed_port(self):
        text = ('// free-port-probe: nothing listens\n'
                'let port = TcpListener::bind("127.0.0.1:0").unwrap().local_addr().unwrap().port();\n')
        self.assertEqual(len(free_ports.problems("a.rs", text)), 1)

    HELPER = ('fn bind() -> (TcpListener, SocketAddr) {\n'
              '    let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n'
              '    let address = listener.local_addr().unwrap();\n'
              '    (listener, address)\n'
              '}\n\n')

    def test_a_port_from_a_helper_that_binds_and_is_then_dropped_is_refused(self):
        text = self.HELPER + ('fn a() {\n'
                              '    let (listener, address) = bind();\n'
                              '    drop(listener);\n'
                              '    assert!(TcpStream::connect(address).is_err());\n'
                              '}\n')
        self.assertEqual([line.split(":")[1] for line in free_ports.problems("a.rs", text)], ["8"])
        single = self.HELPER.replace("-> (TcpListener, SocketAddr)", "-> TcpListener").replace("    (listener, address)\n", "    listener\n") + (
            'fn a() {\n'
            '    let listener = bind();\n'
            '    let address = listener.local_addr().unwrap();\n'
            '    drop(listener);\n'
            '    assert!(TcpStream::connect(address).is_err());\n'
            '}\n')
        self.assertEqual(len(free_ports.problems("a.rs", single)), 1)

    def test_a_helper_listener_that_is_kept_or_dropped_without_its_address_passes(self):
        kept = self.HELPER + ('fn a() {\n'
                              '    let (listener, address) = bind();\n'
                              '    std::thread::spawn(move || serve(listener));\n'
                              '    send(address);\n'
                              '}\n')
        dropped_after = self.HELPER + ('fn a() {\n'
                                       '    let (listener, address) = bind();\n'
                                       '    send(address);\n'
                                       '    drop(listener);\n'
                                       '}\n')
        other = 'fn bind() -> (Thing, Other) {\n    make()\n}\nfn a() {\n    let (x, y) = bind();\n    drop(x);\n    use_it(y);\n}\n'
        for text in (kept, dropped_after, other):
            self.assertEqual(free_ports.problems("a.rs", text), [], text)

    def test_bind_then_drop_on_later_lines_is_refused(self):
        text = ('fn a() {\n'
                '    let listener = std::net::TcpListener::bind("127.0.0.1:0").unwrap();\n'
                '    let address = listener.local_addr().unwrap();\n'
                '    drop(listener);\n'
                '    assert!(TcpStream::connect(address).is_err());\n'
                '}\n')
        self.assertEqual([line.split(":")[1] for line in free_ports.problems("a.rs", text)], ["2"])

    def test_a_block_whose_value_is_the_port_is_refused(self):
        text = ('fn free_port() -> u16 {\n'
                '    let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n'
                '    listener.local_addr().unwrap().port()\n'
                '}\n')
        self.assertEqual(len(free_ports.problems("a.rs", text)), 1)

    def test_a_block_that_ends_with_the_name_or_a_result_of_the_port_is_refused(self):
        for end in ('    let port = listener.local_addr().unwrap().port();\n    port\n',
                    '    let port = listener.local_addr()?.port();\n    Ok(port)\n',
                    '    let address = listener.local_addr().unwrap();\n    address.port()\n',
                    '    Ok(listener.local_addr()?.port())\n'):
            text = 'fn free_port() {\n    let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n' + end + '}\n'
            self.assertEqual(len(free_ports.problems("a.rs", text)), 1, text)

    def test_the_port_of_a_listener_that_a_server_took_passes(self):
        text = ('fn start() -> u16 {\n'
                '    let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n'
                '    let port = listener.local_addr().unwrap().port();\n'
                '    std::thread::spawn(move || serve(listener));\n'
                '    port\n'
                '}\n')
        self.assertEqual(free_ports.problems("a.rs", text), [])

    def test_a_listener_dropped_when_its_port_is_done_with_passes(self):
        text = ('fn a() {\n'
                '    let listener = TcpListener::bind("127.0.0.1:0").unwrap();\n'
                '    let port = listener.local_addr().unwrap().port();\n'
                '    connect(port);\n'
                '    drop(listener);\n'
                '}\n'
                'fn b(port: u16) {}\n')
        self.assertEqual(free_ports.problems("a.rs", text), [])

    def test_the_tree_has_none(self):
        self.assertEqual(free_ports.main([]), 0)

    def test_a_file_is_closed_after_it_is_scanned(self):
        with StringIO("") as source:
            with patch.object(free_ports, "open", return_value=source, create=True):
                self.assertEqual(free_ports.main(["a.rs"]), 0)
            self.assertTrue(source.closed)


if __name__ == "__main__":
    unittest.main()
