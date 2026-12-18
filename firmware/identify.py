"""Passive macOS USB inventory. No USB requests, disk access or mode changes."""
import json
import plistlib
import subprocess


def registry(*options):
    result = subprocess.check_output(['/usr/sbin/ioreg', '-a', '-l', *options])
    return plistlib.loads(result)


def walk(node):
    yield node
    for child in node.get('IORegistryEntryChildren', []):
        yield from walk(child)


def describe(device):
    product = device['idProduct']
    name = device['IORegistryEntryName']
    report = {
        'usb_id': f'10d6:{product:04x}',
        'vendor': device.get('USB Vendor Name'),
        'product': device.get('USB Product Name'),
        'bcdDevice': f"{device.get('bcdDevice', 0):04x}",
        'interfaces': [],
        'logical_units': [],
    }
    roots = registry('-r', '-n', name)
    matches = [root for root in roots if root.get('IORegistryEntryID') == device['IORegistryEntryID']]
    if len(matches) != 1:
        raise SystemExit('USB registry changed. Repeat inventory.')
    for node in walk(matches[0]):
        kind = node.get('IOObjectClass')
        if kind == 'IOUSBHostInterface':
            report['interfaces'].append({key: node.get(key) for key in (
                'bInterfaceClass', 'bInterfaceSubClass', 'bInterfaceProtocol', 'bNumEndpoints')})
        elif kind == 'IOSCSILogicalUnitNub':
            report['logical_units'].append({
                'media_bytes': [x.get('Size') for x in walk(node) if x.get('IOObjectClass') == 'IOMedia'],
                'inquiry': {key: node.get(key) for key in (
                    'Vendor Identification', 'Product Identification', 'Product Revision Level')},
            })
    return report


if __name__ == '__main__':
    devices = [describe(d) for d in walk(registry('-p', 'IOUSB')) if d.get('idVendor') == 0x10d6]
    print(json.dumps(devices, indent=2))
