"""ML layer exceptions."""

from __future__ import annotations

from models.common import PlatformError


class MLError(PlatformError):
    """Base exception for ML layer errors."""

    def __init__(self, message: str, *, code: str = "ml_error") -> None:
        super().__init__(message, code=code)


class ModelNotFoundError(MLError):
    """Raised when a requested model is not registered."""

    def __init__(self, model_id: str) -> None:
        super().__init__(f"Model not found: {model_id}", code="model_not_found")
        self.model_id = model_id


class ModelRegistrationError(MLError):
    """Raised when model registration fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="model_registration_error")


class ModelValidationError(MLError):
    """Raised when model validation fails."""

    def __init__(self, message: str, *, errors: tuple[str, ...] = ()) -> None:
        super().__init__(message, code="model_validation_error")
        self.errors = errors


class ModelNotFittedError(MLError):
    """Raised when inference or prediction is requested on an unfitted model."""

    def __init__(self, message: str = "Model is not fitted. Call train() or fit() first.") -> None:
        super().__init__(message, code="model_not_fitted")


class SingleClassDataError(MLError):
    """Raised when training data contains only a single class for a multi-class estimator."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="single_class_data")


class InvalidLabelError(MLError):
    """Raised when labels are invalid, non-binary, or missing."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_label")


class InsufficientSamplesError(MLError):
    """Raised when sample count is less than the required minimum."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="insufficient_samples")


class FeatureDimensionMismatchError(MLError):
    """Raised when input feature dimensions do not match fitted model dimensions."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="feature_dimension_mismatch")


class TrainingError(MLError):
    """Raised when training operations fail."""

    def __init__(self, message: str, *, job_id: str | None = None) -> None:
        super().__init__(message, code="training_error")
        self.job_id = job_id


class TrainingStateError(MLError):
    """Raised when an invalid training state transition is attempted."""

    def __init__(self, job_id: str, current_state: str, operation: str) -> None:
        super().__init__(
            f"Cannot {operation} training job '{job_id}' in state '{current_state}'",
            code="training_state_error",
        )
        self.job_id = job_id
        self.current_state = current_state
        self.operation = operation


class InferenceError(MLError):
    """Raised when inference operations fail."""

    def __init__(self, message: str, *, model_id: str | None = None) -> None:
        super().__init__(message, code="inference_error")
        self.model_id = model_id


class EvaluationError(MLError):
    """Raised when evaluation operations fail."""

    def __init__(self, message: str, *, evaluation_id: str | None = None) -> None:
        super().__init__(message, code="evaluation_error")
        self.evaluation_id = evaluation_id


class FeaturePipelineError(MLError):
    """Raised when feature pipeline operations fail."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="feature_pipeline_error")


class FeatureEngineeringError(FeaturePipelineError):
    """Raised when point-in-time feature extraction or generation fails."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class UnfittedPipelineError(FeaturePipelineError):
    """Raised when transform is called on an unfitted stateful pipeline."""

    def __init__(
        self,
        message: str = "Pipeline is not fitted. Call fit() before transform().",
    ) -> None:
        super().__init__(message)


class InvalidFitPartitionError(FeaturePipelineError):
    """Raised when fit is called on a non-training partition (e.g. validation or test)."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class FeaturePreprocessingError(FeaturePipelineError):
    """Base exception for feature transformation and data cleaning errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class MissingFeatureValueError(FeaturePreprocessingError):
    """Raised when a feature value is missing and policy='raise'."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class NonFiniteFeatureError(FeaturePreprocessingError):
    """Raised when a non-finite feature value (inf, nan) is encountered and policy='raise'."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class UnexpectedFeatureColumnError(FeaturePreprocessingError):
    """Raised when an unexpected feature column is encountered in transform data."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class MissingFeatureColumnError(FeaturePreprocessingError):
    """Raised when a feature column present in training is missing during transform."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class ConstantFeatureColumnError(FeaturePreprocessingError):
    """Raised when a constant feature column is encountered and policy='raise'."""

    def __init__(self, message: str) -> None:
        super().__init__(message)


class MLRegistryError(MLError):
    """Raised when ML registry operations fail."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="ml_registry_error")


class WalkForwardError(MLError):
    """Base exception for all walk-forward validation errors."""

    def __init__(self, message: str, *, code: str = "walk_forward_error") -> None:
        super().__init__(message, code=code)


class InvalidSplitConfigError(WalkForwardError):
    """Raised when walk-forward split configuration is invalid or impossible."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_split_config")


class InsufficientDataError(WalkForwardError):
    """Raised when data is insufficient to satisfy the requested split configuration."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="insufficient_data")


class NonChronologicalDataError(WalkForwardError):
    """Raised when timestamps are not in strictly chronological order."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="non_chronological_data")


class DuplicateTimestampError(WalkForwardError):
    """Raised when duplicate timestamps are encountered under a strict duplicate policy."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="duplicate_timestamp")


class InvalidTimestampError(WalkForwardError):
    """Raised when a sample timestamp is invalid or has incompatible timezone info."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="invalid_timestamp")


class LabelHorizonError(WalkForwardError):
    """Raised when a label horizon is missing, negative, or invalid."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="label_horizon_error")


class DataLeakageError(WalkForwardError):
    """Raised when data or label leakage is detected across cross-validation partitions."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="data_leakage")


class DuplicateSymbolTimestampError(WalkForwardError):
    """Raised when duplicate timestamps are encountered for the same symbol."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="duplicate_symbol_timestamp")


class MalformedSampleError(WalkForwardError):
    """Raised when a sample lacks required symbol/timestamp fields or contains invalid types."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="malformed_sample")


class MarketCalendarMismatchError(WalkForwardError):
    """Raised when an observation timestamp violates its market session operating hours."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="market_calendar_mismatch")


class StaggeredAlignmentError(WalkForwardError):
    """Raised when multi-symbol temporal alignment encounters unresolvable alignment errors."""

    def __init__(self, message: str) -> None:
        super().__init__(message, code="staggered_alignment_error")
