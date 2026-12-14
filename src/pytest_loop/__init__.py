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
		# Note 5: Collection errors stop execution unless pytest can continue.
		if session.testsfailed and not session.config.option.continue_on_collection_errors:
			error_count = session.testsfailed
			error_suffix = "" if error_count == 1 else "s"
			raise session.Interrupted(f"{error_count} error{error_suffix} during collection")

		# Note 6: Collection-only mode must report items without running them.
		if session.config.option.collectonly:
			return True

		start_time: float = time.monotonic()
		total_time: float = self._get_total_time(session)
		delay = self._get_delay_time(session)
		# Note 7: Reject invalid pauses only when a duration loop can use them.
		if total_time > 0 and (not math.isfinite(delay) or delay < 0):
			raise InvalidTimeParameterError("Delay must be a finite, non-negative number.")
		previous_state = (self.__class__._start_time, self.__class__._total_duration, self.__class__._finished)
		self.__class__._active_runs += 1
		self.__class__._start_time = start_time
		self.__class__._total_duration = total_time
		self.__class__._finished = total_time == 0

		count: int = 0

		# Note 8: The finally block restores shared state even when pytest stops.
		try:
			# Note 9: Count mode runs one pass; duration mode repeats until finished.
			while session.items:
				count += 1

				# Note 10: Each pass visits the collected test items in order.
				for index, item in enumerate(session.items):
					# Note 1: Later passes must not reuse an earlier test report.
					item._report_sections.clear()  # clear reports for new test
					self._last_in_iteration = index + 1 == len(session.items)
					# Note 11: Reset teardown status at each pass boundary.
					if self._last_in_iteration:
						self._teardown_failed = False

					# Note 12: Show progress only when repetition has a time limit.
					if total_time > SHORTEST_AMOUNT_OF_TIME:
						self._print_loop_count(count)

					# Note 13: Reuse the first item only to preserve duration fixtures.
					if self._last_in_iteration:
						next_item = session.items[0] if total_time > 0 else None
					# Note 14: Otherwise pytest tears down toward the next item.
					else:
						next_item = session.items[index + 1]
					item.config.hook.pytest_runtest_protocol(item=item, nextitem=next_item)
					# Note 15: Honor pytest's failure signal before starting more tests.
					if session.shouldfail:
						raise session.Failed(session.shouldfail)
					# Note 16: A stop request also ends the current pass immediately.
					if session.shouldstop:
						raise session.Interrupted(session.shouldstop)
				# Note 17: Pause after teardown failure only if another pass remains.
				if self._teardown_failed and not self.is_duration_mode_finished():
					time.sleep(delay)
				# Note 18: A final teardown failure closes the duration loop.
				if self._teardown_failed and self.is_duration_mode_finished():
					self.__class__._finished = True
				# Note 19: Count mode and completed duration mode both exit the loop.
				if total_time == 0 or self.__class__._finished:
					break
			return True
		finally:
			self.__class__._active_runs -= 1
			# Note 20: Nested runs restore the state that was active before them.
			if self.__class__._active_runs:
				self.__class__._start_time, self.__class__._total_duration, self.__class__._finished = previous_state
			# Note 21: The outermost run leaves shared duration state inactive.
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
		# Note 22: Stop duration looping before pytest releases fixtures on failure.
		if self._total_duration > 0 and (item.session.shouldfail or item.session.shouldstop):
			self.__class__._finished = True
		outcome = yield
		# Note 23: Count-based tests use pytest's ordinary fixture teardown.
		if self._total_duration <= 0:
			return
		# Note 24: A failed teardown is recorded and handled after this hook exits.
		if outcome.excinfo:
			self._teardown_failed = self._last_in_iteration
			return

		# Note 25: Custom fixture handling runs only after normal teardown succeeds.
		try:
			session = item.session
			# Note 26: Repeated execution of one item still needs function cleanup.
			if self._last_in_iteration and nextitem is item:
				# The same item must still release its function-scoped fixtures.
				self._teardown_exact(item, item.parent)

			# Note 27: Pytest stop signals require immediate release of all fixtures.
			if session.shouldfail or session.shouldstop:
				self.__class__._finished = True
				self._teardown_exact(item, None)
			# Note 28: Only the last item decides whether a duration pass is done.
			elif self._last_in_iteration:
				# Note 29: Wait between passes only while time remains.
				if not self.is_duration_mode_finished():
					time.sleep(self._get_delay_time(session))
				# Note 30: Release fixtures when the deadline has elapsed.
				if self.is_duration_mode_finished():
					self.__class__._finished = True
					self._teardown_exact(item, None)
		# Note 31: Preserve teardown errors so pytest can report them.
		except BaseException as error:
			self._teardown_failed = self._last_in_iteration
			# Note 32: Newer outcome objects can retain an exception directly.
			if hasattr(outcome, "force_exception"):
				outcome.force_exception(error)
			# Note 33: Older outcome objects propagate the exception normally.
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
		# Note 2: Pytest changed this private method's arguments across versions.
		# Note 34: Match the call to the installed pytest signature.
		if "item" in inspect.signature(teardown).parameters:
			teardown(item, nextitem)
		# Note 35: Older pytest versions accept only the next node.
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
		# Note 36: NaN and infinity are invalid as well as negative durations.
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

	# Note 3: An explicit fixture name avoids Python mangling this dunder method.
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
		# Note 37: The internal fixture is needed only for repeated tests.
		if count > 1:
			# Note 38: Indirect parametrization supplies the current loop value.
			try:
				return request.param
			# Note 39: unittest classes cannot receive pytest's indirect parameter.
			except AttributeError as error:
				# Note 40: Warn for this known limitation instead of masking the test.
				if issubclass(request.cls, TestCase):
					warnings.warn("Repeating unittest class tests not supported", stacklevel=2)
				# Note 41: Other missing parameters indicate an unsupported setup.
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

		# Note 42: A marker overrides the command-line default for this test.
		if m is not None:
			count = int(m.args[0])
		# Note 43: A single run needs no extra fixture parameter.
		if count > 1:
			# Note 4: Indirect params pass each loop value through the fixture.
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
