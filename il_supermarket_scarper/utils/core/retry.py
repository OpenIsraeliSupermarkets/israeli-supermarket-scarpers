import logging
import random
import re
import time
import importlib
import inspect

from datetime import datetime
from functools import partial

import functools


def _simple_decorator(caller):
    """Turns caller into a decorator.
    Unlike decorator module, function signature is not preserved.

    :param caller: caller(f, *args, **kwargs)
    """

    def decor(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            return caller(func, *args, **kwargs)

        return wrapper

    return decor


try:
    decorator = importlib.import_module("decorator").decorator
except ImportError:
    decorator = _simple_decorator


logging_logger = logging.getLogger(__name__)


def __retry_internal(  # pylint: disable=broad-except,too-many-locals
    func,
    exceptions=Exception,
    tries=-1,
    delay=0,
    max_delay=None,
    backoff=1,
    timeout=None,
    max_timeout=None,
    backoff_timeout=1,
    jitter=0,
    logger=logging_logger,
):
    """
    Executes a function and retries it if it failed.

    :param f: the function to execute.
    :param exceptions: an exception or a tuple of exceptions to catch. default: Exception.
    :param tries: the maximum number of attempts. default: -1 (infinite).
    :param delay: initial delay between attempts. default: 0.
    :param max_delay: the maximum value of delay. default: None (no limit).
    :param backoff: multiplier applied to delay between attempts. default: 1 (no backoff).
    :param jitter: extra seconds added to delay between attempts. default: 0.
                   fixed if a number, random if a range tuple (min, max)
    :param logger: logger.warning(fmt, error, delay) will be called on failed attempts.
                   default: retry.logging_logger. if None, logging is disabled.
    :returns: the result of the f function.
    """
    _tries, _delay = tries, delay
    _timeout = timeout
    while _tries:
        datetime_start = datetime.now()
        try:
            if timeout:
                return func(timeout=_timeout)
            return func()
        except exceptions as error:  # pylint: disable=broad-except
            measured_seconds = (datetime.now() - datetime_start).total_seconds()
            _tries -= 1
            is_final_attempt = not _tries

            if logger is not None:
                # Log summary for retries, full trace only on final failure
                error_type = type(error).__name__
                error_msg = str(error)
                # Truncate long error messages
                if len(error_msg) > 200:
                    error_msg = error_msg[:200] + "..."

                logger.warning(
                    "%s: %s (timeout=%s, measured=%s, retries_left=%d, retrying in %s seconds)",
                    error_type,
                    error_msg,
                    _timeout,
                    measured_seconds,
                    _tries,
                    _delay,
                )

                # Only log full stack trace on final failure
                if is_final_attempt:
                    logger.error_execption(error)

            if is_final_attempt:
                raise

            time.sleep(_delay)
            _delay *= backoff

            if _timeout:
                _timeout += backoff_timeout

            if isinstance(jitter, tuple):
                _delay += random.uniform(*jitter)
            else:
                _delay += jitter

            if max_delay is not None:
                _delay = min(_delay, max_delay)

            if max_timeout is not None:
                _timeout = min(_timeout, max_timeout)
    raise ValueError("shouldn't be called!")


def retry(
    exceptions=Exception,
    tries=-1,
    delay=0,
    max_delay=None,
    backoff=1,
    timeout=None,
    max_timeout=None,
    backoff_timeout=1,
    jitter=0,
    logger=logging_logger,
):
    """Returns a retry decorator.

    :param exceptions: an exception or a tuple of exceptions to catch. default: Exception.
    :param tries: the maximum number of attempts. default: -1 (infinite).
    :param delay: initial delay between attempts. default: 0.
    :param max_delay: the maximum value of delay. default: None (no limit).
    :param backoff: multiplier applied to delay between attempts. default: 1 (no backoff).
    :param jitter: extra seconds added to delay between attempts. default: 0.
                   fixed if a number, random if a range tuple (min, max)
    :param logger: logger.warning(fmt, error, delay) will be called on failed attempts.
                   default: retry.logging_logger. if None, logging is disabled.
    :returns: a retry decorator.
    """

    @decorator
    def retry_decorator(func, *fargs, **fkwargs):
        args = fargs if fargs else []
        kwargs = fkwargs if fkwargs else {}
        return __retry_internal(
            partial(func, *args, **kwargs),
            exceptions,
            tries,
            delay,
            max_delay,
            backoff,
            timeout,
            max_timeout,
            backoff_timeout,
            jitter,
            logger,
        )

    return retry_decorator


def retry_call(
    func,
    fargs=None,
    fkwargs=None,
    exceptions=Exception,
    tries=-1,
    delay=0,
    max_delay=None,
    backoff=1,
    jitter=0,
    logger=logging_logger,
):
    """
    Calls a function and re-executes it if it failed.

    :param f: the function to execute.
    :param fargs: the positional arguments of the function to execute.
    :param fkwargs: the named arguments of the function to execute.
    :param exceptions: an exception or a tuple of exceptions to catch. default: Exception.
    :param tries: the maximum number of attempts. default: -1 (infinite).
    :param delay: initial delay between attempts. default: 0.
    :param max_delay: the maximum value of delay. default: None (no limit).
    :param backoff: multiplier applied to delay between attempts. default: 1 (no backoff).
    :param jitter: extra seconds added to delay between attempts. default: 0.
                   fixed if a number, random if a range tuple (min, max)
    :param logger: logger.warning(fmt, error, delay) will be called on failed attempts.
                   default: retry.logging_logger. if None, logging is disabled.
    :returns: the result of the f function.
    """
    args = fargs if fargs else []
    kwargs = fkwargs if fkwargs else {}
    return __retry_internal(
        partial(func, *args, **kwargs),
        exceptions,
        tries,
        delay,
        max_delay,
        backoff,
        jitter,
        logger,
    )


def retry_files(num_of_retrys=2, arg_name="file_name_regex"):
    """retry only ceritin files"""

    @decorator
    def retry_files_decorator(func, *fargs, **fkwargs):
        args = fargs if fargs else []
        kwargs = fkwargs if fkwargs else {}
        return __retry_files(func, args, kwargs, arg_name, num_of_retrys=num_of_retrys)

    return retry_files_decorator


def __retry_files(
    func,
    args,
    kwargs,
    arg_name,
    num_of_retrys=1,
    logger=logging_logger,
):
    retry_list: list = []
    all_results = []
    for i in range(num_of_retrys):
        logger.info("File Retry: Itreation #%s,retry_list=%s", i, retry_list)

        if retry_list:
            # retry only the failed file names via an exact-name regex
            args_names = inspect.getfullargspec(func).args
            assert arg_name in args_names, f"{arg_name} wasn't found in {args_names}."

            retry_pattern = "^(?:" + "|".join(
                re.escape(name) for name in retry_list
            ) + ")$"
            arg_list = list(args)
            arg_list[args_names.index(arg_name)] = retry_pattern
            args = tuple(arg_list)

        results = func(*args, **kwargs)

        # next iteration
        retry_list, other_results = compute_retry(results)

        all_results.extend(other_results)
        # if there is not files in the retry list, break
        if len(retry_list) == 0:
            break

    return all_results


def compute_retry(results):
    """find the files to retry"""
    files_to_retry = []
    other_results = []
    for result in results:
        if result["restart_and_retry"]:
            files_to_retry.append(result["file_name"])
        else:
            other_results.append(result)
    return files_to_retry, other_results
