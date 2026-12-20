"""dynalite conftest."""

from unittest.mock import Mock

from dynalite_devices_lib.network import Panel
from dynalite_devices_lib.temperature import DynalitePanelTemperatureDevice
import pytest

from .common import create_mock_device

from tests.components.light.conftest import mock_light_profiles  # noqa: F401


@pytest.fixture
def mock_temperature_device() -> Mock:
    """Mock a Dynalite panel temperature device."""
    mock_dev = create_mock_device("sensor", DynalitePanelTemperatureDevice)
    mock_dev.unique_id = "dynalite_device_fd_26_temperature"
    mock_dev.item_name = "Temperature"
    mock_dev.parent = Mock(spec=Panel, device_code=0xFD, box=26)
    mock_dev.parent.name = "Living room"
    mock_dev.temperature = 21.5
    mock_dev.available = True
    return mock_dev
