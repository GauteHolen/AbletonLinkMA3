from PySide6.QtNetwork import QAbstractSocket, QNetworkInterface


def available_interfaces():
    result = set()
    for interface in QNetworkInterface.allInterfaces():
        if not interface.flags() & QNetworkInterface.InterfaceFlag.IsUp:
            continue
        for entry in interface.addressEntries():
            address = entry.ip()
            if address.protocol() in (
                QAbstractSocket.NetworkLayerProtocol.IPv4Protocol,
                QAbstractSocket.NetworkLayerProtocol.IPv6Protocol,
            ):
                result.add((interface.name(), address.toString()))
    return sorted(result)
