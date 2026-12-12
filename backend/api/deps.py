"""FastAPI dependency wiring. Routers never import a concrete engine."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from backend.core.contracts.protocols import (
    AdaptiveEngineProtocol,
    DataEngineProtocol,
    RegressionEngineProtocol,
)


def get_data_engine(request: Request) -> DataEngineProtocol:
    return request.app.state.data


def get_regression_engine(request: Request) -> RegressionEngineProtocol:
    return request.app.state.regression


def get_adaptive_engine(request: Request) -> AdaptiveEngineProtocol:
    return request.app.state.adaptive


DataEngineDep = Annotated[DataEngineProtocol, Depends(get_data_engine)]
RegressionEngineDep = Annotated[RegressionEngineProtocol, Depends(get_regression_engine)]
AdaptiveEngineDep = Annotated[AdaptiveEngineProtocol, Depends(get_adaptive_engine)]
