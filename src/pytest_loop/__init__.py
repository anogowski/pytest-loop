# -*- coding: utf-8 -*-
# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://www.mozilla.org/en-US/MPL/2.0/.

# System Imports
import inspect
import math
import re
import shutil
import time
import logging
import warnings
from unittest import TestCase

# PyTest Imports
import pytest
from pluggy import HookspecMarker
from _pytest.main import Session
from _pytest.config import Config
from pytest import FixtureRequest

SECONDS_IN_HOUR: float = 3600
SECONDS_IN_MINUTE: float = 60
SHORTEST_AMOUNT_OF_TIME: float = 0
hookspec = HookspecMarker("pytest")


class InvalidTimeParameterError(Exception):
	pass


class UnexpectedError(Exception):
	pass


def pytest_addoption(parser):
	"""
	Add our command line options.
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
	    '--loop',
	    action='store',
	    default=1,
	    type=int,
	    help='The number of times to loop each test',
	)

	pytest_loop.addoption(
	    '--loop-scope',
	    action='store',
	    default='function',
	    type=str,
	    choices=('function', 'class', 'module', 'session'),
	    help='Scope for looping tests',
	)


@pytest.hookimpl(trylast=True)
def pytest_configure(config: Config):
	config.addinivalue_line('markers', 'loop(n): run the given test function `n` times.')
	config.pluginmanager.register(PyTest_Loop(config), PyTest_Loop.name)


class PyTest_Loop:
	name = 'pytest-loop'
	_start_time = 0.0
	_total_duration = 0.0
	_finished = True
	_active_runs = 0

	@classmethod
	def is_duration_mode_finished(cls) -> bool:
		"""Return whether duration looping has reached its final teardown."""
		return cls._finished or time.monotonic() - cls._start_time > cls._total_duration

	def __init__(self, config: Config):
		# turn debug prints on only if "-vv" or more passed
		level = logging.DEBUG if config.option.verbose > 1 else logging.INFO
		self.logger = logging.getLogger(self.name)
		self.logger.setLevel(level)
		self._last_in_iteration = False
		self._teardown_failed = False

	@hookspec(firstresult=True)
	def pytest_runtestloop(self, session: Session) -> bool:
		"""
		Reimplement the test loop but loop for the user defined amount of time.
		"""
		if session.testsfailed and not session.config.option.continue_on_collection_errors:
			raise session.Interrupted("%d error%s during collection" % (session.testsfailed, "s" if session.testsfailed != 1 else ""))

		if session.config.option.collectonly:
			return True

		start_time: float = time.monotonic()
		total_time: float = self._get_total_time(session)
		delay = self._get_delay_time(session)
		if total_time > 0 and (not math.isfinite(delay) or delay < 0):
			raise InvalidTimeParameterError("Delay must be a finite, non-negative number.")
		previous_state = (self.__class__._start_time, self.__class__._total_duration, self.__class__._finished)
		self.__class__._active_runs += 1
		self.__class__._start_time = start_time
		self.__class__._total_duration = total_time
		self.__class__._finished = total_time == 0

		count: int = 0

		try:
			while session.items:
				count += 1

				for index, item in enumerate(session.items):
					item._report_sections.clear()  # clear reports for new test
					self._last_in_iteration = index + 1 == len(session.items)
					if self._last_in_iteration:
						self._teardown_failed = False

					if total_time > SHORTEST_AMOUNT_OF_TIME:
						self._print_loop_count(count)
						item._nodeid = self._set_nodeid(item._nodeid, count)

					if self._last_in_iteration:
						next_item = session.items[0] if total_time > 0 else None
					else:
						next_item = session.items[index + 1]
					item.config.hook.pytest_runtest_protocol(item=item, nextitem=next_item)
					if session.shouldfail:
						raise session.Failed(session.shouldfail)
					if session.shouldstop:
						raise session.Interrupted(session.shouldstop)
				if self._teardown_failed and not self.is_duration_mode_finished():
					time.sleep(delay)
				if self._teardown_failed and self.is_duration_mode_finished():
					self.__class__._finished = True
				if total_time == 0 or self.__class__._finished:
					break
			return True
		finally:
			self.__class__._active_runs -= 1
			if self.__class__._active_runs:
				self.__class__._start_time, self.__class__._total_duration, self.__class__._finished = previous_state
			else:
				self.__class__._total_duration = 0.0
				self.__class__._finished = True
			self._last_in_iteration = False

	@pytest.hookimpl(hookwrapper=True, tryfirst=True)
	def pytest_runtest_teardown(self, item, nextitem):
		if self._total_duration > 0 and (item.session.shouldfail or item.session.shouldstop):
			self.__class__._finished = True
		outcome = yield
		if self._total_duration <= 0:
			return
		if outcome.excinfo:
			self._teardown_failed = self._last_in_iteration
			return

		try:
			session = item.session
			if self._last_in_iteration and nextitem is item:
				# The same item must still release its function-scoped fixtures.
				self._teardown_exact(item, item.parent)

			if session.shouldfail or session.shouldstop:
				self.__class__._finished = True
				self._teardown_exact(item, None)
			elif self._last_in_iteration:
				if not self.is_duration_mode_finished():
					time.sleep(self._get_delay_time(session))
				if self.is_duration_mode_finished():
					self.__class__._finished = True
					self._teardown_exact(item, None)
		except BaseException as error:
			self._teardown_failed = self._last_in_iteration
			if hasattr(outcome, "force_exception"):
				outcome.force_exception(error)
			else:
				raise

	def _teardown_exact(self, item, nextitem):
		teardown = item.session._setupstate.teardown_exact
		if "item" in inspect.signature(teardown).parameters:
			teardown(item, nextitem)
		else:
			teardown(nextitem)

	def _set_nodeid(self, nodeid: str, count: int) -> str:
		"""
		Helper function to set the loop count when using duration.

		:param nodeid: Name of test function.
		:param count: Current loop count.
		:return: Formatted string for test name.
		"""
		pattern = r"\[ \d+ \]"
		run_str = f"[ {count} ]"
		if re.search(pattern, nodeid):
			nodeid = re.sub(pattern, run_str, nodeid)
		else:
			nodeid = nodeid + run_str
		return nodeid

	def _get_delay_time(self, session: Session) -> float:
		"""
		Helper function to extract the delay time from the session.

		:param session: Pytest session object.
		:return: Returns the delay time for each test loop.
		"""
		return session.config.option.delay

	def _get_total_time(self, session: Session) -> float:
		"""
		Takes all the user available time options, adds them and returns it in seconds.

		:param session: Pytest session object.
		:return: Returns total amount of time in seconds.
		"""
		hours_in_seconds = session.config.option.hours * SECONDS_IN_HOUR
		minutes_in_seconds = session.config.option.minutes * SECONDS_IN_MINUTE
		seconds = session.config.option.seconds
		total_time = hours_in_seconds + minutes_in_seconds + seconds
		if not math.isfinite(total_time) or total_time < SHORTEST_AMOUNT_OF_TIME:
			raise InvalidTimeParameterError(f"Total time must be finite and at least {SHORTEST_AMOUNT_OF_TIME}!")
		return total_time

	def _timed_out(self, session: Session, start_time: float) -> bool:
		"""
		Helper function to check if the user specified amount of time has lapsed.

		:param session: Pytest session object.
		:return: Returns True if the timeout has expired, False otherwise.
		"""
		return time.monotonic() - start_time > self._get_total_time(session)

	def _print_loop_count(self, count: int):
		"""
		Helper function to simply print out what loop number we're on.

		:param count: The number to print.
		:return: None.
		"""
		column_length = shutil.get_terminal_size().columns
		print("\n")
		print(f" Loop # {count} ".center(column_length, "="))
		print("\n")

	@pytest.fixture()
	def __pytest_loop_step_number(self, request: FixtureRequest):
		"""
		Fixture function to set step number for loop.

		:param request: The number to print.
		:return: request.param.
		"""
		marker = request.node.get_closest_marker("loop")
		count = marker and marker.args[0] or request.config.option.loop
		if count > 1:
			try:
				return request.param
			except AttributeError:
				if issubclass(request.cls, TestCase):
					warnings.warn("Repeating unittest class tests not supported")
				else:
					raise UnexpectedError("This call couldn't work with pytest-loop. "
					                      "Please consider raising an issue with your usage.")

	@pytest.hookimpl(trylast=True)
	def pytest_generate_tests(self, metafunc):
		"""
		Hook function to create tests based on loop value.

		:param metafunc: pytest metafunction
		:return: None.
		"""
		count = metafunc.config.option.loop
		m = metafunc.definition.get_closest_marker('loop')

		if m is not None:
			count = int(m.args[0])
		if count > 1:
			metafunc.fixturenames.append("__pytest_loop_step_number")

			def make_progress_id(i, n=count) -> str:
				return f' {i+1} / {n} '

			scope = metafunc.config.option.loop_scope
			metafunc.parametrize('__pytest_loop_step_number', range(count), indirect=True, ids=make_progress_id, scope=scope)
