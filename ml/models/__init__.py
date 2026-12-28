"""ML models package."""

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

__all__ = [
    "EVTTailResult",
    "GPDParameters",
    "HARConfig",
    "HARVolatilityModel",
    "LogisticRegressionConfig",
    "MLModel",
    "ModelArtifact",
    "ModelMetadata",
    "ModelRegistry",
    "PeaksOverThresholdEVT",
    "PredictiveBandResult",
    "PredictiveVolatilityBands",
    "RidgeLinearRegression",
    "RiskCategory",
    "RiskGateEvaluationResult",
    "RiskGateThresholds",
    "ShrinkageHARModel",
    "TabularLogisticRegression",
    "VolatilityRiskGate",
    "compute_newey_west_covariance",
    "compute_realized_semivariance",
    "estimate_dof_shrinkage_weight",
    "estimate_inner_cv_shrinkage_weight",
    "get_model_definition_registry",
    "reset_model_definition_registry",
]
