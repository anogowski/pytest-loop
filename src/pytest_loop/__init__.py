# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://www.mozilla.org/en-US/MPL/2.0/.

"""Provide pytest test-looping by count or duration.

The plugin adds command-line options during pytest configuration and controls
repeated execution through pytest's runtime hooks.

Steps
-----
1. Register loop options and the marker during pytest configuration.
2. Expand count-based loops during collection.
3. Repeat complete test passes for duration-based loops.

Notes
-----
Count-based loops are expanded during test parametrization. Duration-based
loops repeat complete test passes until their time limit is reached.
"""

# System Imports
import inspect
import logging
import math
import shutil
import time
import warnings
from unittest import TestCase

# PyTest Imports
import pytest
from _pytest.config import Config
from _pytest.main import Session
from pluggy import HookspecMarker
from pytest import FixtureRequest

SECONDS_IN_HOUR: float = 3600
SECONDS_IN_MINUTE: float = 60
SHORTEST_AMOUNT_OF_TIME: float = 0
hookspec = HookspecMarker("pytest")


class InvalidTimeParameterError(Exception):
	"""Represent an invalid duration or delay configuration.

	Steps
	-----
	1. Surface a negative or non-finite timing value as a plugin error.
	"""

	pass


class UnexpectedError(Exception):
	"""Represent an unsupported loop-fixture state.

	Steps
	-----
	1. Surface a missing loop parameter when pytest cannot classify the test.
	"""

	pass


def pytest_addoption(parser):
	"""Register pytest-loop command-line options.

	Add count, duration, delay, and fixture-scope options to pytest.

	Steps
	-----
	1. Create a dedicated pytest option group.
	2. Register each supported loop option with its default and validation.

	Parameters
	----------
	parser : pytest.Parser
		Pytest's command-line option parser.
	"""
	pytest_loop = parser.getgroup("loop")
	pytest_loop.addoption(
		"--delay",
		action="store",
		default=0,
		type=float,
		help="The amount of time to wait between each test loop.",
	)
	pytest_loop.addoption(
		"--hours",
		action="store",
		default=0,
		type=float,
		help="The number of hours to loop the tests for.",
	)
	pytest_loop.addoption(
		"--minutes",
		action="store",
		default=0,
		type=float,
		help="The number of minutes to loop the tests for.",
	)
	pytest_loop.addoption(
		"--seconds",
		action="store",
		default=0,
		type=float,
		help="The number of seconds to loop the tests for.",
	)

	pytest_loop.addoption(
		"--loop",
		action="store",
		default=1,
		type=int,
		help="The number of times to loop each test",
	)

	pytest_loop.addoption(
		"--loop-scope",
		action="store",
		default="function",
		type=str,
		choices=("function", "class", "module", "session"),
		help="Scope for looping tests",
	)


@pytest.hookimpl(trylast=True)
def pytest_configure(config: Config):
	"""Register the loop marker and the plugin instance.

	This hook makes the marker available to pytest and installs the runtime
	hook implementation for the current test session.

	Steps
	-----
	1. Register the ``loop`` marker description.
	2. Create and register the plugin instance.

	Parameters
	----------
	config : _pytest.config.Config
		Pytest's configuration object for this test session.
	"""
	config.addinivalue_line("markers", "loop(n): run the given test function `n` times.")
	config.pluginmanager.register(PyTest_Loop(config), PyTest_Loop.name)


class PyTest_Loop:
	"""Implement count-based and duration-based test repetition.

	The plugin delegates count-based repetition to pytest parametrization and
	controls repeated execution directly for duration-based runs.

	Steps
	-----
	1. Receive pytest configuration and establish per-run state.
	2. Repeat collected tests according to count or duration options.
	3. Coordinate fixture teardown with each loop's completion.
	"""

	name = "pytest-loop"
	_start_time = 0.0
	_total_duration = 0.0
	_finished = True
	_active_runs = 0

	@classmethod
	def is_duration_mode_finished(cls) -> bool:
		"""Return whether duration looping has reached its final teardown.

		Check the shared completion flag and, while a duration loop is active,
		compare the monotonic clock with the requested duration.

		Steps
		-----
		1. Return immediately when looping has already finished.
		2. Otherwise compare elapsed monotonic time with the duration limit.

		Returns
		-------
		bool
			Whether duration looping has stopped or its time limit has elapsed.
		"""
		return cls._finished or time.monotonic() - cls._start_time > cls._total_duration

	def __init__(self, config: Config):
		"""Initialize per-run logging and teardown state.

		Choose a logging level from pytest's verbosity and initialize the
		per-instance state used while running repeated tests.

		Steps
		-----
		1. Select debug logging only for high verbosity.
		2. Configure the plugin logger.
		3. Reset iteration and teardown state.

		Parameters
		----------
		config : _pytest.config.Config
			Pytest's configuration object for this test session.
		"""
		# turn debug prints on only if "-vv" or more passed
		level = logging.DEBUG if config.option.verbose > 1 else logging.INFO
		self.logger = logging.getLogger(self.name)
		self.logger.setLevel(level)
		self._last_in_iteration = False
		self._teardown_failed = False

	@hookspec(firstresult=True)
	def pytest_runtestloop(self, session: Session) -> bool:
		"""Run collected tests repeatedly until the configured limit is met.

		Count-based runs use the collected items once because collection has
		already expanded them into loop parameters. Duration-based runs repeat
		the items until a complete pass reaches the time limit.

		Steps
		-----
		1. Respect collection-only mode and validate timing options.
		2. Initialize shared duration state and execute each collected item.
		3. Stop on pytest's failure or stop signals.
		4. Restore shared state even when execution raises an exception.

		Parameters
		----------
		session : _pytest.main.Session
			The active pytest test session.

		Returns
		-------
		bool
			Whether this hook handled the test-running loop.
		"""
		# Note 1: Collection errors prevent tests from running unless pytest is configured to continue.
		if session.testsfailed and not session.config.option.continue_on_collection_errors:
			error_count = session.testsfailed
			error_suffix = "" if error_count == 1 else "s"
			raise session.Interrupted(f"{error_count} error{error_suffix} during collection")

		# Note 2: Collection-only mode reports discovered tests without executing them.
		if session.config.option.collectonly:
			return True

		start_time: float = time.monotonic()
		total_time: float = self._get_total_time(session)
		delay = self._get_delay_time(session)
		# Note 3: Delays matter only in timed runs, where invalid waits must be rejected.
		if total_time > 0 and (not math.isfinite(delay) or delay < 0):
			raise InvalidTimeParameterError("Delay must be a finite, non-negative number.")
		previous_state = (self.__class__._start_time, self.__class__._total_duration, self.__class__._finished)
		self.__class__._active_runs += 1
		self.__class__._start_time = start_time
		self.__class__._total_duration = total_time
		self.__class__._finished = total_time == 0

		count: int = 0

		# Note 4: Keep shared timing state recoverable if pytest interrupts execution.
		try:
			# Note 5: Count mode needs one pass; timed mode continues until its deadline.
			while session.items:
				count += 1

				# Note 6: Run each collected test in order during every pass.
				for index, item in enumerate(session.items):
					# Note 7: A reused item must not carry reports over from its previous run.
					item._report_sections.clear()  # clear reports for new test
					self._last_in_iteration = index + 1 == len(session.items)
					# Note 8: Reset the failure flag at the boundary between passes.
					if self._last_in_iteration:
						self._teardown_failed = False

					# Note 9: Pass banners are useful for timed runs, not ordinary count loops.
					if total_time > SHORTEST_AMOUNT_OF_TIME:
						self._print_loop_count(count)

					# Note 10: Point the final timed item back to the first item to retain fixtures.
					if self._last_in_iteration:
						next_item = session.items[0] if total_time > 0 else None
					# Note 11: Intermediate items let pytest tear down fixtures before the next test.
					else:
						next_item = session.items[index + 1]
					item.config.hook.pytest_runtest_protocol(item=item, nextitem=next_item)
					# Note 12: Stop before another test starts when pytest has recorded a failure.
					if session.shouldfail:
						raise session.Failed(session.shouldfail)
					# Note 13: Respect pytest's explicit request to stop the session.
					if session.shouldstop:
						raise session.Interrupted(session.shouldstop)
				# Note 14: Retry after a teardown failure only if the duration window remains open.
				if self._teardown_failed and not self.is_duration_mode_finished():
					time.sleep(delay)
				# Note 15: A teardown failure at the deadline ends the timed run.
				if self._teardown_failed and self.is_duration_mode_finished():
					self.__class__._finished = True
				# Note 16: Count mode and completed duration mode both have a clear exit condition.
				if total_time == 0 or self.__class__._finished:
					break
			return True
		# Note 17: Cleanup runs on normal completion and on exceptions from pytest hooks.
		finally:
			self.__class__._active_runs -= 1
			# Note 18: A nested run must restore the outer run's shared timing state.
			if self.__class__._active_runs:
				self.__class__._start_time, self.__class__._total_duration, self.__class__._finished = previous_state
			# Note 19: The final run leaves the class-level duration state inactive.
			else:
				self.__class__._total_duration = 0.0
				self.__class__._finished = True
			self._last_in_iteration = False

	@pytest.hookimpl(hookwrapper=True, tryfirst=True)
	def pytest_runtest_teardown(self, item, nextitem):
		"""Keep fixture teardown aligned with the final repeated test pass.

		Retain fixtures between duration passes, then tear them down when
		looping ends or pytest requests an early stop.

		Steps
		-----
		1. Let pytest run the item's normal teardown.
		2. Preserve active fixtures between duration passes.
		3. Release fixtures after the final pass or a teardown failure.

		Parameters
		----------
		item : _pytest.nodes.Item
			The test item whose teardown is running.
		nextitem : _pytest.nodes.Item or None
			The next item pytest plans to run, if any.

		Yields
		------
		None
			Control to pytest while it runs the item's normal teardown.
		"""
		# Note 20: Stop timed repetition before pytest handles a requested interruption.
		if self._total_duration > 0 and (item.session.shouldfail or item.session.shouldstop):
			self.__class__._finished = True
		outcome = yield
		# Note 21: Count-based tests use pytest's normal fixture teardown path.
		if self._total_duration <= 0:
			return
		# Note 22: Defer teardown errors so the outer loop can decide whether to retry.
		if outcome.excinfo:
			self._teardown_failed = self._last_in_iteration
			return

		# Note 23: Custom fixture handling is needed only after ordinary teardown succeeds.
		try:
			session = item.session
			# Note 24: Reusing one item as nextitem can keep its function fixtures alive.
			if self._last_in_iteration and nextitem is item:
				# The same item must still release its function-scoped fixtures.
				self._teardown_exact(item, item.parent)

			# Note 25: Pytest stop signals require releasing every active fixture immediately.
			if session.shouldfail or session.shouldstop:
				self.__class__._finished = True
				self._teardown_exact(item, None)
			# Note 26: Only the final item in a pass can decide whether that pass is complete.
			elif self._last_in_iteration:
				# Note 27: Wait between passes only while there is time left to run again.
				if not self.is_duration_mode_finished():
					time.sleep(self._get_delay_time(session))
				# Note 28: Release fixtures once the requested duration has elapsed.
				if self.is_duration_mode_finished():
					self.__class__._finished = True
					self._teardown_exact(item, None)
		# Note 29: Preserve teardown exceptions so pytest can report them to the user.
		except BaseException as error:
			self._teardown_failed = self._last_in_iteration
			# Note 30: Newer pytest outcomes can retain the exception for normal reporting.
			if hasattr(outcome, "force_exception"):
				outcome.force_exception(error)
			# Note 31: Older outcome objects propagate the exception through the hook.
			else:
				raise

	def _teardown_exact(self, item, nextitem):
		"""Call pytest's fixture teardown hook with its supported signature.

		Pytest versions differ in whether ``teardown_exact`` accepts the
		current item as an argument, so inspect the callable before invoking it.

		Steps
		-----
		1. Read the bound teardown method from the active session.
		2. Match the call to the method's available parameters.

		Parameters
		----------
		item : _pytest.nodes.Item
			The item whose fixture state may need to be torn down.
		nextitem : _pytest.nodes.Node or None
			The next node used to determine which fixtures remain active.
		"""
		teardown = item.session._setupstate.teardown_exact
		# Note 32: Pytest versions differ on whether this private method accepts item.
		if "item" in inspect.signature(teardown).parameters:
			teardown(item, nextitem)
		# Note 33: Older signatures identify fixture cleanup using only the next node.
		else:
			teardown(nextitem)

	def _get_delay_time(self, session: Session) -> float:
		"""Read the configured pause between duration-loop passes.

		Use the delay value parsed by pytest's command-line configuration.

		Steps
		-----
		1. Read the delay option from the active session configuration.

		Parameters
		----------
		session : _pytest.main.Session
			The active pytest test session.

		Returns
		-------
		float
			The configured delay in seconds.
		"""
		return session.config.option.delay

	def _get_total_time(self, session: Session) -> float:
		"""Convert the configured hours, minutes, and seconds to seconds.

		Combine the three duration options into a single value and reject
		negative or non-finite results.

		Steps
		-----
		1. Convert hours and minutes to seconds.
		2. Add the configured seconds.
		3. Validate that the total is finite and non-negative.

		Parameters
		----------
		session : _pytest.main.Session
			The active pytest test session.

		Returns
		-------
		float
			The total requested duration in seconds.

		Raises
		------
		InvalidTimeParameterError
			If the combined duration is negative or not finite.
		"""
		hours_in_seconds = session.config.option.hours * SECONDS_IN_HOUR
		minutes_in_seconds = session.config.option.minutes * SECONDS_IN_MINUTE
		seconds = session.config.option.seconds
		total_time = hours_in_seconds + minutes_in_seconds + seconds
		# Note 34: Reject NaN and infinity as well as negative durations.
		if not math.isfinite(total_time) or total_time < SHORTEST_AMOUNT_OF_TIME:
			raise InvalidTimeParameterError(f"Total time must be finite and at least {SHORTEST_AMOUNT_OF_TIME}!")
		return total_time

	def _timed_out(self, session: Session, start_time: float) -> bool:
		"""Check whether the requested duration has elapsed.

		Measure elapsed time with the monotonic clock so system clock changes
		do not affect duration-loop decisions.

		Steps
		-----
		1. Read the configured duration.
		2. Compare it with the elapsed monotonic time.

		Parameters
		----------
		session : _pytest.main.Session
			The active pytest test session.
		start_time : float
			The monotonic-clock value recorded when looping started.

		Returns
		-------
		bool
			Whether the configured duration has elapsed.
		"""
		return time.monotonic() - start_time > self._get_total_time(session)

	def _print_loop_count(self, count: int):
		"""Print a terminal banner for a duration-loop pass.

		Center the current pass number across the available terminal width.

		Steps
		-----
		1. Read the terminal width.
		2. Print a centered pass-number banner.

		Parameters
		----------
		count : int
			The current pass number.
		"""
		column_length = shutil.get_terminal_size().columns
		print("\n")
		print(f" Loop # {count} ".center(column_length, "="))
		print("\n")

	# Note 35: An explicit fixture name avoids Python name-mangling this dunder method.
	@pytest.fixture(name="__pytest_loop_step_number")
	def __pytest_loop_step_number(self, request: FixtureRequest):
		"""Provide the current count-loop parameter to pytest.

		Read the parameter created during collection and expose it to tests
		that request the internal loop fixture.

		Steps
		-----
		1. Determine the effective loop count from the marker or option.
		2. Return pytest's indirect parameter when looping is enabled.
		3. Report unsupported ``unittest.TestCase`` repetition.

		Parameters
		----------
		request : _pytest.fixtures.FixtureRequest
			Pytest's request object, including the current indirect parameter.

		Returns
		-------
		int or None
			The zero-based loop parameter, or ``None`` when looping is disabled.
		"""
		marker = request.node.get_closest_marker("loop")
		count = marker and marker.args[0] or request.config.option.loop
		# Note 36: A single run has no indirect parameter for the internal fixture to read.
		if count > 1:
			# Note 37: Accessing request.param is the supported path for indirect parametrization.
			try:
				return request.param
			# Note 38: pytest cannot supply this parameter to unittest.TestCase methods.
			except AttributeError as error:
				# Note 39: Warn about the known unittest limitation without failing collection.
				if issubclass(request.cls, TestCase):
					warnings.warn("Repeating unittest class tests not supported", stacklevel=2)
				# Note 40: Other missing parameters indicate an unsupported plugin state.
				else:
					raise UnexpectedError("This call couldn't work with pytest-loop. Please consider raising an issue with your usage.") from error

	@pytest.hookimpl(trylast=True)
	def pytest_generate_tests(self, metafunc):
		"""Parametrize tests when a count-based loop is requested.

		Add an indirect fixture parameter for each repetition and use pytest's
		configured fixture scope to control its lifetime.

		Steps
		-----
		1. Read the command-line loop count and any test marker override.
		2. Add the internal fixture and readable parameter identifiers.
		3. Parametrize the test at the requested scope when the count exceeds one.

		Parameters
		----------
		metafunc : _pytest.python.Metafunc
			Pytest's collection-time interface for parametrizing a test.
		"""
		count = metafunc.config.option.loop
		m = metafunc.definition.get_closest_marker("loop")

		# Note 41: A test marker takes precedence over the command-line default.
		if m is not None:
			count = int(m.args[0])
		# Note 42: A single execution does not need generated loop parameters.
		if count > 1:
			# Note 43: Indirect parametrization delivers each generated value through the fixture.
			metafunc.fixturenames.append("__pytest_loop_step_number")

			def make_progress_id(i, n=count) -> str:
				"""Format one loop parameter as a readable progress identifier.

				Steps
				-----
				1. Convert the zero-based parameter index to a one-based value.
				2. Include that value and the total count in the identifier.

				Parameters
				----------
				i : int
					The zero-based index of the current loop parameter.
				n : int, default=count
					The total number of loop parameters.

				Returns
				-------
				str
					A progress identifier in ``current / total`` form.
				"""
				return f" {i + 1} / {n} "

			scope = metafunc.config.option.loop_scope
			metafunc.parametrize("__pytest_loop_step_number", range(count), indirect=True, ids=make_progress_id, scope=scope)
