import os
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

from django.test import SimpleTestCase

from .judge import evaluate_code

JAVA_ECHO = 'public class Main{public static void main(String[] a){System.out.println("%s");}}'


class JudgeTests(SimpleTestCase):
    def test_python_runs_with_input(self):
        out, err = evaluate_code('print(int(input()) * 2)', 'python', '21')
        self.assertEqual((out.strip(), err), ('42', ''))

    def test_cpp_runs_with_input(self):
        code = '#include<iostream>\nint main(){int a;std::cin>>a;std::cout<<a*2;}'
        out, err = evaluate_code(code, 'cpp', '21')
        self.assertEqual((out.strip(), err), ('42', ''))

    def test_cpp_compile_error_shows_compiler_message(self):
        out, err = evaluate_code('int main(){ return x; }', 'cpp', '')
        self.assertTrue(err.startswith('Compilation Error'))

    def test_infinite_loop_is_time_limit_exceeded(self):
        out, err = evaluate_code('while True: pass', 'python', '')
        self.assertEqual(err, 'Time Limit Exceeded')

    def test_server_secrets_are_not_visible_to_user_code(self):
        code = 'import os; print(os.environ.get("GEMINI_API_KEY"), os.environ.get("SECRET_KEY"))'
        with mock.patch.dict(os.environ, {'GEMINI_API_KEY': 'k', 'SECRET_KEY': 's'}):
            out, err = evaluate_code(code, 'python', '')
        self.assertEqual(out.strip(), 'None None')

    def test_memory_limit(self):
        out, err = evaluate_code('x = bytearray(1024 * 1024 * 1024)', 'python', '')
        self.assertIn('MemoryError', err)

    def test_concurrent_java_submissions_do_not_mix(self):
        with ThreadPoolExecutor(4) as pool:
            results = list(pool.map(
                lambda i: evaluate_code(JAVA_ECHO % i, 'java', ''), range(4)))
        self.assertEqual([out.strip() for out, _ in results], ['0', '1', '2', '3'])
