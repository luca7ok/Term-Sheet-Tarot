def require_train_seed(seed: int) -> None:
    """D4 training uses seeds below 100000; G3 reserved seeds start at 100000."""
    if not 0 <= seed < 100000:
        raise ValueError(f"training seed must be in [0, 100000), got {seed}")


def require_eval_seed(seed: int) -> None:
    """G3 evaluation uses the locked seed range starting at 100000."""
    if seed < 100000:
        raise ValueError(f"evaluation seed must be at least 100000, got {seed}")
