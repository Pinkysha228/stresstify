from typing import Any, Dict, Iterable, List, Optional

MB = 1024 * 1024
SEED = b'stresstify'


def mean(values: Iterable[Optional[float]]) -> Optional[float]:
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 2) if values else None


def check_duration(duration_sec: float):
    if not 0 <= duration_sec < float('inf'):
        raise ValueError("duration_sec must be a non-negative finite number")


def make_result(test: str, duration: float, error_count: int, errors: List[Dict[str, Any]],
                reason: Optional[str], warnings: List[str], telemetry, interrupted: bool,
                **extra) -> Dict[str, Any]:
    """The part of a result all tests share. 'failed' means errors were found,
    'inconclusive' that the test couldn't check what it promises. An interrupted test
    keeps the errors it found, but never passes."""
    if interrupted:
        reason = 'interrupted by Ctrl+C'
    status = 'failed' if error_count else 'inconclusive' if reason else 'passed'
    data = telemetry.finish()
    return {
        'test': test,
        'status': status,
        'stable': status == 'passed',
        'duration_sec': round(duration, 2),
        'error_count': error_count,
        'errors': errors,
        'inconclusive_reason': reason,
        'interrupted': interrupted,
        'warnings': warnings,
        **extra,
        **data,
    }
