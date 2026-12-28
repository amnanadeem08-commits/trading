"""ML layer public API."""

from ml.evaluation.classification_evaluator import (
    ClassificationMetrics,
    FoldClassificationMetrics,
    WalkForwardModelEvaluation,
    compute_classification_metrics,
)
from ml.evaluation.evaluation_result import EvaluationResult, EvaluationState
from ml.evaluation.evaluator import Evaluator, InMemoryEvaluator
from ml.evaluation.metrics import EvaluationMetrics
from ml.exceptions import (
    ConstantFeatureColumnError,
    DataLeakageError,
    DuplicateSymbolTimestampError,
    DuplicateTimestampError,
    EvaluationError,
    FeatureDimensionMismatchError,
    FeatureEngineeringError,
    FeaturePipelineError,
    FeaturePreprocessingError,
    InferenceError,
    InsufficientDataError,
    InsufficientSamplesError,
    InvalidFitPartitionError,
    InvalidLabelError,
    InvalidSplitConfigError,
    InvalidTimestampError,
    LabelHorizonError,
    MalformedSampleError,
    MarketCalendarMismatchError,
    MissingFeatureColumnError,
    MissingFeatureValueError,
    MLError,
    MLRegistryError,
    ModelNotFittedError,
    ModelNotFoundError,
    ModelRegistrationError,
    ModelValidationError,
    NonChronologicalDataError,
    NonFiniteFeatureError,
    SingleClassDataError,
    StaggeredAlignmentError,
    TrainingError,
    TrainingStateError,
    UnexpectedFeatureColumnError,
    UnfittedPipelineError,
    WalkForwardError,
)
from ml.features.feature_metadata import FeatureMetadata
from ml.features.feature_pipeline import FeaturePipeline, IdentityFeaturePipeline
from ml.features.feature_set import FeatureSet
from ml.features.historical_dataset_builder import (
    LeakageSafeMLDatasetBuilder,
    MLDatasetSplits,
)
from ml.features.preprocessing_contracts import (
    FeatureColumnStats,
    FittedScalerState,
    PreprocessingConfig,
)
from ml.features.stateful_pipeline import (
    MinMaxScalerPipeline,
    RobustScalerPipeline,
    StandardScalerPipeline,
    StatefulFeaturePipeline,
    fit_fold_pipeline,
    transform_fold,
)
from ml.inference.inference_context import InferenceContext
from ml.inference.prediction_result import PredictionResult
from ml.inference.predictor import InMemoryPredictor, Predictor
from ml.lifecycle.ml_lifecycle_manager import (
    MLLifecycleEvent,
    MLLifecycleEventType,
    MLLifecycleManager,
)
from ml.models.extreme_value_theory import (
    EVTTailResult,
    GPDParameters,
    PeaksOverThresholdEVT,
)
from ml.models.har_robustness import (
    PredictiveBandResult,
    PredictiveVolatilityBands,
    ShrinkageHARModel,
    compute_realized_semivariance,
    estimate_dof_shrinkage_weight,
    estimate_inner_cv_shrinkage_weight,
)
from ml.models.har_volatility import (
    HARConfig,
    HARVolatilityModel,
    RidgeLinearRegression,
    compute_newey_west_covariance,
)
from ml.models.model import MLModel, ModelArtifact
from ml.models.model_metadata import ModelMetadata
from ml.models.model_registry import (
    ModelRegistry,
    get_model_definition_registry,
    reset_model_definition_registry,
)
from ml.models.risk_gating import (
    RiskCategory,
    RiskGateEvaluationResult,
    RiskGateThresholds,
    VolatilityRiskGate,
)
from ml.models.tabular_baseline import (
    LogisticRegressionConfig,
    TabularLogisticRegression,
)
from ml.registry.ml_registry import (
    MLRegistry,
    ModelLifecycleState,
    get_ml_registry,
    reset_ml_registry,
)
from ml.training.trainer import InMemoryTrainer, Trainer
from ml.training.training_job import (
    TERMINAL_TRAINING_STATES,
    TrainingContext,
    TrainingJob,
    TrainingJobState,
)
from ml.training.training_result import TrainingResult
from ml.training.walk_forward_trainer import WalkForwardTrainer
from ml.validation.contracts import (
    SplitResult,
    TimeSample,
    WalkForwardConfig,
    WalkForwardFold,
)
from ml.validation.multi_symbol import (
    MultiSymbolAligner,
    MultiSymbolDataset,
    MultiSymbolSample,
    MultiSymbolWalkForwardSplitter,
    validate_market_session,
)
from ml.validation.walk_forward import (
    PurgedWalkForwardSplitter,
    normalize_samples,
    validate_fold_leakage,
)
from ml.versioning.model_version import ModelVersion

__all__ = [
    "TERMINAL_TRAINING_STATES",
    "ClassificationMetrics",
    "ConstantFeatureColumnError",
    "DataLeakageError",
    "DuplicateSymbolTimestampError",
    "DuplicateTimestampError",
    "EVTTailResult",
    "EvaluationError",
    "EvaluationMetrics",
    "EvaluationResult",
    "EvaluationState",
    "Evaluator",
    "FeatureColumnStats",
    "FeatureDimensionMismatchError",
    "FeatureEngineeringError",
    "FeatureMetadata",
    "FeaturePipeline",
    "FeaturePipelineError",
    "FeaturePreprocessingError",
    "FeatureSet",
    "FittedScalerState",
    "FoldClassificationMetrics",
    "GPDParameters",
    "HARConfig",
    "HARVolatilityModel",
    "IdentityFeaturePipeline",
    "InMemoryEvaluator",
    "InMemoryPredictor",
    "InMemoryTrainer",
    "InferenceContext",
    "InferenceError",
    "InsufficientDataError",
    "InsufficientSamplesError",
    "InvalidFitPartitionError",
    "InvalidLabelError",
    "InvalidSplitConfigError",
    "InvalidTimestampError",
    "LabelHorizonError",
    "LeakageSafeMLDatasetBuilder",
    "LogisticRegressionConfig",
    "MLDatasetSplits",
    "MLError",
    "MLLifecycleEvent",
    "MLLifecycleEventType",
    "MLLifecycleManager",
    "MLModel",
    "MLRegistry",
    "MLRegistryError",
    "MalformedSampleError",
    "MarketCalendarMismatchError",
    "MinMaxScalerPipeline",
    "MissingFeatureColumnError",
    "MissingFeatureValueError",
    "ModelArtifact",
    "ModelLifecycleState",
    "ModelMetadata",
    "ModelNotFittedError",
    "ModelNotFoundError",
    "ModelRegistrationError",
    "ModelRegistry",
    "ModelValidationError",
    "ModelVersion",
    "MultiSymbolAligner",
    "MultiSymbolDataset",
    "MultiSymbolSample",
    "MultiSymbolWalkForwardSplitter",
    "NonChronologicalDataError",
    "NonFiniteFeatureError",
    "PeaksOverThresholdEVT",
    "PredictionResult",
    "PredictiveBandResult",
    "PredictiveVolatilityBands",
    "Predictor",
    "PreprocessingConfig",
    "PurgedWalkForwardSplitter",
    "RidgeLinearRegression",
    "RiskCategory",
    "RiskGateEvaluationResult",
    "RiskGateThresholds",
    "RobustScalerPipeline",
    "ShrinkageHARModel",
    "SingleClassDataError",
    "SplitResult",
    "StaggeredAlignmentError",
    "StandardScalerPipeline",
    "StatefulFeaturePipeline",
    "TabularLogisticRegression",
    "TimeSample",
    "Trainer",
    "TrainingContext",
    "TrainingError",
    "TrainingJob",
    "TrainingJobState",
    "TrainingResult",
    "TrainingStateError",
    "UnexpectedFeatureColumnError",
    "UnfittedPipelineError",
    "VolatilityRiskGate",
    "WalkForwardConfig",
    "WalkForwardError",
    "WalkForwardFold",
    "WalkForwardModelEvaluation",
    "WalkForwardTrainer",
    "compute_classification_metrics",
    "compute_newey_west_covariance",
    "compute_realized_semivariance",
    "estimate_dof_shrinkage_weight",
    "estimate_inner_cv_shrinkage_weight",
    "fit_fold_pipeline",
    "get_ml_registry",
    "get_model_definition_registry",
    "normalize_samples",
    "reset_ml_registry",
    "reset_model_definition_registry",
    "transform_fold",
    "validate_fold_leakage",
    "validate_market_session",
]
