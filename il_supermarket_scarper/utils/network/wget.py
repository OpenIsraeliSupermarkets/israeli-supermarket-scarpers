"""The wget fallback for HTTP downloads."""

import asyncio
import io
import shutil
import tempfile
from html import unescape

from il_supermarket_scarper.utils.core.logger import Logger
from ..files.large_content import LargeContent, spool_min_bytes
from .download_budget import deadline_error, download_deadline_seconds


async def wget_file_to_memory(file_link, timeout=30, deadline_seconds=None):
    """Download a file to memory with wget (fallback when requests fails).
    ``deadline_seconds`` bounds the whole run, retries included (#256)."""
    file_link = unescape(file_link)
    if not shutil.which("wget"):
        raise FileNotFoundError("wget is not installed")
    if deadline_seconds is None:
        deadline_seconds = download_deadline_seconds()

    Logger.debug(f"trying to download file {file_link} to memory (wget fallback).")

    # wget writes to a temp file, so a big file never sits in memory (#260).
    output = tempfile.TemporaryFile()  # pylint: disable=consider-using-with
    try:
        # exec, not a shell: killing the process must kill wget itself.
        process = await asyncio.create_subprocess_exec(
            "wget",
            f"--timeout={timeout}",
            "--output-document=-",
            file_link,
            stdout=output,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            _, std_err = await asyncio.wait_for(
                process.communicate(), timeout=deadline_seconds
            )
        except asyncio.TimeoutError as error:
            raise deadline_error(
                f"{file_link} (wget)", deadline_seconds, output.tell()
            ) from error
        finally:
            if process.returncode is None:
                process.kill()
                await process.wait()

        std_err_text = std_err.decode("utf-8", errors="ignore")
        Logger.debug(f"Wget stderr {std_err_text}")
        if process.returncode != 0:
            Logger.error(f"wget failed with return code {process.returncode}")
            raise FileNotFoundError(f"File download failed, stderr: {std_err_text}")
    except BaseException:
        output.close()
        raise

    size = output.seek(0, io.SEEK_END)
    if size >= spool_min_bytes():
        return LargeContent(output, size)
    with output:
        output.seek(0)
        return output.read()
