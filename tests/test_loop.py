# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://www.mozilla.org/en-US/MPL/2.0/.

from typing import Final
import pytest
from pytest import Pytester, RunResult

pytest_plugins = "pytester",


class Test_Loop:

	def test_no_loop(self, testdir: Pytester):
		testdir.makepyfile("""
            def test_no_loop(request):
                fixtures = request.fixturenames
                assert "__pytest_loop_step_number" not in fixtures
        """)
		result: RunResult = testdir.runpytest('-v', '--loop', '1')
		result.stdout.fnmatch_lines([
		    '*test_no_loop.py::test_no_loop PASSED*',
		    '*1 passed*',
		])
		assert result.ret == 0

	def test_can_loop(self, testdir: Pytester):
		testdir.makepyfile("""
            def test_loop():
                pass
        """)
		result: RunResult = testdir.runpytest('--loop', '2')
		result.stdout.fnmatch_lines(['*2 passed*'])
		assert result.ret == 0

	def test_mark_loop_decorator_is_registered(self, testdir: Pytester):
		result: RunResult = testdir.runpytest('--markers')
		result.stdout.fnmatch_lines(['@pytest.mark.loop(n): run the given test function `n` times.'])
		assert result.ret == 0

	def test_mark_loop_decorator(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            @pytest.mark.loop(3)
            def test_mark_loop_decorator():
                pass
        """)
		result: RunResult = testdir.runpytest()
		result.stdout.fnmatch_lines(['*3 passed*'])
		assert result.ret == 0

	def test_mark_loop_decorator_loop_once(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            @pytest.mark.loop(1)
            def test_mark_loop_decorator_loop_once():
                pass
        """)
		result: RunResult = testdir.runpytest('--loop', '10')
		result.stdout.fnmatch_lines(['*1 passed*'])
		assert result.ret == 0

	def test_parametrize(self, testdir: Pytester):
		RGX_1: Final[str] = r".+test_loop\[\w\- 1 / 2 \] PASSED"
		RGX_2: Final[str] = r".+test_loop\[\w\- 2 / 2 \] PASSED"
		testdir.makepyfile("""
            import pytest
            @pytest.mark.parametrize('x', ['a', 'b', 'c'])
            def test_loop(x):
                pass
        """)
		result: RunResult = testdir.runpytest('-v', '--loop', '2')
		result.stdout.re_match_lines([RGX_1, RGX_2, RGX_1, RGX_2, RGX_1, RGX_2], consecutive=True)
		result.assert_outcomes(passed=6)
		assert result.ret == 0

	def test_parametrized_fixture(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            @pytest.fixture(params=['a', 'b', 'c'])
            def parametrized_fixture(request):
                return request.param

            def test_loop(parametrized_fixture):
                pass
        """)
		result: RunResult = testdir.runpytest('--loop', '2')
		result.assert_outcomes(passed=6)
		assert result.ret == 0

	def test_step_number(self, testdir: Pytester):
		RGX: Final[str] = r".+test_loop\[ \d / 5 \] PASSED"
		testdir.makepyfile("""
            import pytest
            expected_steps = iter(range(5))
            def test_loop(__pytest_loop_step_number):
                assert next(expected_steps) == __pytest_loop_step_number
                if __pytest_loop_step_number == 4:
                    assert not list(expected_steps)
        """)
		result: RunResult = testdir.runpytest('-v', '--loop', '5')
		result.assert_outcomes(passed=5)
		result.stdout.re_match_lines([RGX, RGX, RGX, RGX, RGX], consecutive=True)
		assert result.ret == 0

	def test_invalid_option(self, testdir: Pytester):
		testdir.makepyfile("""
            def test_loop():
                pass
        """)
		result: RunResult = testdir.runpytest('--loop', 'a')
		assert result.ret == 4

	def test_unittest_test(self, testdir: Pytester):
		testdir.makepyfile("""
            from unittest import TestCase

            class ClassStyleTest(TestCase):
                def test_this(self):
                    assert 1
        """)
		result: RunResult = testdir.runpytest('-v', '--loop', '2')
		result.stdout.fnmatch_lines([
		    '*test_unittest_test.py::ClassStyleTest::test_this PASSED*',
		    '*1 passed*',
		])

	def test_ini_file(self, testdir: Pytester):
		testdir.makeini("""
            [pytest]
            addopts = --delay=0 --hours=0 --minutes=0 --seconds=0 --loop=2
        """)

		testdir.makepyfile("""
            import pytest
            @pytest.fixture
            def addopts(request):
                return request.config.getini('addopts')
            def test_ini(addopts):
                assert addopts[0] == "--delay=0"
                assert addopts[1] == "--hours=0"
                assert addopts[2] == "--minutes=0"
                assert addopts[3] == "--seconds=0"
                assert addopts[4] == "--loop=2"
        """)

		result: RunResult = testdir.runpytest("-v")

		# fnmatch_lines does an assertion internally
		# result.stdout.fnmatch_lines([
		#     "*::test_ini[ 1 / 2 ] PASSED*",
		#     "*::test_ini[ 2 / 2 ] PASSED*",
		# ])

		# Make sure that that we get a '0' exit code for the testsuite
		assert result.ret == 0

	@pytest.mark.parametrize("multiple", [False, True])
	def test_duration_preserves_shared_fixtures(self, testdir: Pytester, multiple):
		testdir.makepyfile(test_duration="""
            import pytest
            from pytest_loop import PyTest_Loop

            events = []
            calls = 0

            @pytest.fixture(scope="module", autouse=True)
            def shared():
                events.append("shared setup")
                yield
                events.append("shared teardown")
                assert PyTest_Loop.is_duration_mode_finished()
                assert events.count("shared setup") == 1
                assert events.count("function setup") == 2 * %d
                assert events.count("function teardown") == 2 * %d

            @pytest.fixture(autouse=True)
            def function():
                events.append("function setup")
                yield
                events.append("function teardown")

            def run():
                global calls
                calls += 1
                assert not PyTest_Loop.is_duration_mode_finished()
                if calls == 2 * %d:
                    PyTest_Loop._start_time -= 100

            def test_first():
                run()

            %s
        """ % (2 if multiple else 1, 2 if multiple else 1,
               2 if multiple else 1, "def test_second(): run()" if multiple else ""))
		result = testdir.runpytest("--seconds=60", "-q")
		result.assert_outcomes(passed=4 if multiple else 2)
		assert result.ret == 0

	def test_duration_timeout_during_delay_finalizes(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            from pytest_loop import PyTest_Loop

            calls = 0

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                yield
                assert calls == 1
                assert PyTest_Loop.is_duration_mode_finished()

            def test_once():
                global calls
                calls += 1
        """)
		result = testdir.runpytest("--seconds=0.1", "--delay=0.2", "-q")
		result.assert_outcomes(passed=1)
		assert result.ret == 0

	def test_duration_reports_pass_numbers_without_changing_nodeid(self, testdir: Pytester):
		"""Verify duration passes retain the collected test identifier.

		Steps
		-----
		1. Run two duration-loop passes.
		2. Check the pass banners and the collected item identifier.
		"""
		testdir.makepyfile("""
            from pytest_loop import PyTest_Loop

            calls = 0

            def test_run(request):
                global calls
                assert request.node.nodeid.endswith("::test_run")
                calls += 1
                if calls == 2:
                    PyTest_Loop._start_time -= 100
        """)
		result = testdir.runpytest("--seconds=60", "-v")
		result.assert_outcomes(passed=2)
		result.stdout.fnmatch_lines([
			"*Loop # 1*",
			"*::test_run PASSED*",
			"*Loop # 2*",
			"*::test_run PASSED*",
		])
		assert result.ret == 0

	def test_duration_failure_finalizes_shared_fixtures(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            from pytest_loop import PyTest_Loop

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                yield
                assert PyTest_Loop.is_duration_mode_finished()
                raise RuntimeError("finalizer error")

            def test_failure():
                assert False

            def test_not_reached():
                pass
        """)
		result = testdir.runpytest("--seconds=60", "-x", "-q")
		result.assert_outcomes(failed=1, errors=1)
		result.stdout.fnmatch_lines(["*RuntimeError: finalizer error*"])

	def test_duration_preserves_session_across_modules(self, testdir: Pytester):
		testdir.makeconftest("""
            import pytest
            from pytest_loop import PyTest_Loop

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                state = {"calls": 0, "module_setups": 0, "module_teardowns": 0}
                yield state
                assert PyTest_Loop.is_duration_mode_finished()
                assert state == {"calls": 4, "module_setups": 4, "module_teardowns": 4}

            @pytest.fixture(scope="module", autouse=True)
            def module(shared):
                shared["module_setups"] += 1
                yield
                shared["module_teardowns"] += 1
        """)
		test = """
            from pytest_loop import PyTest_Loop
            def test_run(shared):
                shared["calls"] += 1
                if shared["calls"] == 4:
                    PyTest_Loop._start_time -= 100
        """
		testdir.makepyfile(test_one=test, test_two=test)
		result = testdir.runpytest("--seconds=60", "-q")
		result.assert_outcomes(passed=4)
		assert result.ret == 0

	def test_duration_finalizer_error_is_reported(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            from pytest_loop import PyTest_Loop

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                yield
                raise RuntimeError("final duration teardown failed")

            def test_run():
                PyTest_Loop._start_time -= 100
        """)
		result = testdir.runpytest("--seconds=60", "-q")
		result.assert_outcomes(passed=1, errors=1)
		result.stdout.fnmatch_lines(["*RuntimeError: final duration teardown failed*"])

	def test_duration_stops_after_teardown_error_and_delay(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            from pathlib import Path
            from pytest_loop import PyTest_Loop

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                yield
                assert PyTest_Loop.is_duration_mode_finished()
                Path("finished").write_text("yes")

            @pytest.fixture(autouse=True)
            def function():
                yield
                raise RuntimeError("function teardown failed")

            def test_run():
                pass
        """)
		result = testdir.runpytest("--seconds=0.1", "--delay=0.2", "-q")
		result.assert_outcomes(passed=1, errors=1)
		result.stdout.fnmatch_lines(["*RuntimeError: function teardown failed*"])
		assert testdir.tmpdir.join("finished").read() == "yes"

	def test_duration_state_resets_between_sessions(self, testdir: Pytester):
		testdir.makepyfile("""
            from pytest_loop import PyTest_Loop

            def test_state():
                assert PyTest_Loop.is_duration_mode_finished()
        """)
		first = testdir.runpytest("--seconds=60", "-x", "-q")
		assert first.ret == 1
		second = testdir.runpytest("-q")
		second.assert_outcomes(passed=1)
		assert second.ret == 0

	def test_duration_with_no_tests_exits(self, testdir: Pytester):
		testdir.makepyfile("def helper(): pass")
		result = testdir.runpytest("--seconds=60", "-q")
		assert result.ret == 5

	@pytest.mark.parametrize("option", ["--delay=-1", "--delay=nan", "--seconds=nan"])
	def test_duration_rejects_invalid_time(self, testdir: Pytester, option):
		testdir.makepyfile("def test_example(): pass")
		result = testdir.runpytest("--seconds=60", option, "-q")
		assert result.ret != 0
		result.stdout.fnmatch_lines(["*InvalidTimeParameterError*"])

	def test_duration_interrupt_finalizes(self, testdir: Pytester):
		testdir.makepyfile("""
            import pytest
            from pathlib import Path
            from pytest_loop import PyTest_Loop

            @pytest.fixture(scope="session", autouse=True)
            def shared():
                yield
                assert PyTest_Loop.is_duration_mode_finished()
                Path("finished").write_text("yes")

            def test_interrupt():
                pytest.exit("stop")
        """)
		result = testdir.runpytest("--seconds=60", "-q")
		assert result.ret != 0
		assert testdir.tmpdir.join("finished").read() == "yes"

	def test_duration_state_restored_after_nested_session(self, testdir: Pytester):
		testdir.makepyfile(nested="""
            from pytest_loop import PyTest_Loop
            def test_inner():
                assert PyTest_Loop.is_duration_mode_finished()
        """, test_outer="""
            import pytest
            from pytest_loop import PyTest_Loop
            def test_outer():
                assert not PyTest_Loop.is_duration_mode_finished()
                assert pytest.main(["nested.py", "-q"]) == 0
                assert not PyTest_Loop.is_duration_mode_finished()
                PyTest_Loop._start_time -= 100
        """)
		result = testdir.runpytest("test_outer.py", "--seconds=60", "-q")
		result.assert_outcomes(passed=1)
		assert result.ret == 0
