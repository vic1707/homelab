# Start of expand-root.sh
# Update with: sh /etc/expand-root.sh --update (shows what changed on the wiki, then asks)
if [ "${1:-}" = --update ]
then
  URL="${EXPAND_ROOT_URL:-https://openwrt.org/_export/code/docs/guide-user/advanced/expand_root?codeblock=3}"
  NEW=/tmp/expand-root-update/expand-root.sh
  OLD=/etc/expand-root.sh
  rm -rf "${NEW%/*}"; mkdir -p "${NEW%/*}"
  if ! wget -q -O "${NEW}" "${URL}" \
    || [ "$(head -n 1 "${NEW}")" != "# Start of expand-root.sh" ] \
    || [ "$(tail -n 1 "${NEW}")" != "# End of expand-root.sh" ]
  then
    echo "Could not download the complete script from ${URL}"
    exit 1
  fi
  if cmp -s "${NEW}" "${OLD}"
  then
    echo "Already up to date (downloaded $(date -r "${OLD}"))"
    exit 0
  elif [ ! -f "${OLD}" ]
  then
    cat "${NEW}"
  elif type diff > /dev/null
  then
    diff -u "${OLD}" "${NEW}"
  else
    # No diff in BusyBox by default (install diffutils for a full diff): list removed and added lines
    awk -e 'FNR == 1 { f++ } f == 1 { n[$0]++; next }
      f == 2 { o[$0]++; if (n[$0]-- > 0) next; print "- " $0; next }
      { if (o[$0]-- > 0) next; print "+ " $0 }' "${NEW}" "${OLD}" "${NEW}"
  fi
  echo
  printf "Install this version? [y/N] "
  read -r REPLY
  case "${REPLY}" in [yY]*) ;; *) exit 1 ;; esac
  cd "${NEW%/*}" && sh ./expand-root.sh && echo "Updated /etc/expand-root.sh and the startup scripts"
  exit
fi
# Configure startup scripts
cat << "EOF" > /etc/uci-defaults/70-rootpt-resize
if [ ! -e /etc/rootpt-resize ] \
  && type parted > /dev/null \
  && lock -n /var/lock/root-resize
then
  # At boot this runs before the system log starts, so also log to the kernel log (dmesg, logread)
  log() { logger -t expand-root "$1"; echo "expand-root: $1" > /dev/kmsg; }
  ROOT_BLK="$(readlink -f /sys/dev/block/"$(awk -e \
    '$9=="/dev/root"{print $3; exit}' /proc/self/mountinfo)")"
  ROOT_DISK="/dev/$(basename "${ROOT_BLK%/*}")"
  ROOT_PART="${ROOT_BLK##*[^0-9]}"
  if [ -z "${ROOT_PART}" ] || [ ! -b "${ROOT_DISK}" ]
  then
    log "root (${ROOT_BLK}) is not a partition of a disk, not resizing"
    exit 1
  fi
  diskid() { dd if="${ROOT_DISK}" bs=1 skip=440 count=4 2>/dev/null | hexdump -e '1/4 "%08x"' 2>/dev/null; }
  # Compare raw bytes with cmp, so this also works without hexdump
  idsame() { dd if="${ROOT_DISK}" bs=1 skip=440 count=4 2>/dev/null | cmp -s - /tmp/expand-root.diskid; }
  dd if="${ROOT_DISK}" of=/tmp/expand-root.diskid bs=1 skip=440 count=4 2>/dev/null
  parted -f -s "${ROOT_DISK}" \
    resizepart "${ROOT_PART}" 100%
  # parted gives an MBR disk without boot code a new disk ID. Put the old one back, so every copy of it
  # (cmdline.txt and partuuid.txt on Raspberry Pi, boot scripts on other boards) stays valid
  idsame || { dd if=/tmp/expand-root.diskid of="${ROOT_DISK}" bs=1 seek=440 count=4 conv=notrunc 2>/dev/null; sync; }
  mount_root done
  # Remember which boot resized the partition: 80-rootfs-resize waits for a later one
  cat /proc/sys/kernel/random/boot_id > /etc/rootpt-resize

  # Fallback if the ID could not be put back: point cmdline.txt at the new one (Raspberry Pi, MBR only;
  # on GPT the first partition type is 0xee and partition IDs do not change)
  HEX8="[0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f][0-9a-f]"
  NEW_ID="$(diskid)"
  case "${NEW_ID}" in ${HEX8}) ;; *) NEW_ID="$(blkid -p -s PTUUID -o value "${ROOT_DISK}" 2>/dev/null)" ;; esac
  if ! idsame && [ -e /boot/cmdline.txt ] \
    && [ "$(dd if="${ROOT_DISK}" bs=1 skip=450 count=1 2>/dev/null | hexdump -e '1/1 "%02x"' 2>/dev/null)" != ee ]
  then
    case "${NEW_ID}" in
      ${HEX8})
        sed -i "s/root=PARTUUID=[0-9a-f]\{8\}-[0-9a-f][0-9a-f]/root=PARTUUID=${NEW_ID}-$(printf %02x "${ROOT_PART}")/" /boot/cmdline.txt
        [ -e /boot/partuuid.txt ] && echo "${NEW_ID}" > /boot/partuuid.txt
        ;;
      *)
        log "could not read the new disk ID: set root=PARTUUID=<disk ID>-$(printf %02x "${ROOT_PART}") in /boot/cmdline.txt before rebooting"
        exit 1
        ;;
    esac
  fi

  # Do what /etc/init.d/done would have done: the config restore already happened in this boot,
  # and a backup left behind would be restored again at the next boot
  rm -f /tmp/expand-root.diskid /sysupgrade.tgz /tmp/sysupgrade.tar; sync
  reboot
fi
exit 1
EOF
cat << "EOF" > /etc/uci-defaults/80-rootfs-resize
if [ ! -e /etc/rootfs-resize ] \
  && [ -e /etc/rootpt-resize ] \
  && [ "$(cat /etc/rootpt-resize)" != "$(cat /proc/sys/kernel/random/boot_id)" ] \
  && type losetup > /dev/null \
  && type resize2fs > /dev/null \
  && lock -n /var/lock/root-resize
then
  # At boot this runs before the system log starts, so also log to the kernel log (dmesg, logread)
  log() { logger -t expand-root "$1"; echo "expand-root: $1" > /dev/kmsg; }
  ROOT_BLK="$(readlink -f /sys/dev/block/"$(awk -e \
    '$9=="/dev/root"{print $3; exit}' /proc/self/mountinfo)")"
  ROOT_DEV="/dev/${ROOT_BLK##*/}"
  LOOP_DEV="$(awk -e '$5=="/overlay"{print $9; exit}' \
    /proc/self/mountinfo)"
  mount_root done
  rm -f /sysupgrade.tgz /tmp/sysupgrade.tar
  # Mark this done before resizing: if the resize fails, it is not retried in a reboot loop
  touch /etc/rootfs-resize; sync
  if [ -n "${LOOP_DEV}" ] \
    && [ "$(awk -e '$2=="/overlay"{print $3; exit}' /proc/mounts)" != f2fs ]
  then
    # squashfs image with an ext4 overlay: resize2fs grows it online
    resize2fs -f "${LOOP_DEV}"
    reboot
  elif [ -n "${LOOP_DEV}" ]
  then
    # squashfs image with an f2fs overlay (made when the overlay is 100 MiB or more): f2fs can't be
    # grown while mounted. With it read-only, grow it through a second loop device, then reboot
    if type resize.f2fs > /dev/null \
      && mount -o remount,ro / && mount -o remount,ro /overlay
    then
      F2FS_DEV="$(losetup -f)" && losetup "${F2FS_DEV}" "${LOOP_DEV}" \
        && resize.f2fs "${F2FS_DEV}"
      losetup -d "${F2FS_DEV}"
      reboot
    else
      mount -o remount,rw / 2>/dev/null
      rm -f /etc/rootfs-resize
      log "could not grow the f2fs overlay (install f2fs-tools, or it is busy), not resized"
    fi
  elif mount -o remount,ro /
  then
    # ext4 image: the kernel can't grow OpenWrt's ext4 image online, and resizing it offline while
    # it is mounted read-write corrupts it. With / read-only, check and grow it through a loop
    # device (so the tools don't see it as mounted), then reboot before anything can write to it
    LOOP_DEV="$(losetup -f)" && losetup "${LOOP_DEV}" "${ROOT_DEV}" || LOOP_DEV=""
    FSCK=0
    [ -n "${LOOP_DEV}" ] && type e2fsck > /dev/null && { e2fsck -f -y "${LOOP_DEV}"; FSCK=$?; }
    # e2fsck exit codes 4 and up: errors left uncorrected, or it failed. Don't resize then
    if [ -n "${LOOP_DEV}" ] && [ $(( FSCK & ~3 )) -eq 0 ]
    then
      resize2fs -f "${LOOP_DEV}"
      # resize2fs leaves the resize inode's size stale on these images; e2fsck corrects it
      type e2fsck > /dev/null && e2fsck -f -y "${LOOP_DEV}"
    else
      log "root filesystem not resized (loop device '${LOOP_DEV}', e2fsck exit code ${FSCK})"
    fi
    [ -n "${LOOP_DEV}" ] && losetup -d "${LOOP_DEV}"
    sync
    reboot
  else
    # Something holds / open for writing: try again at the next boot, without rebooting now
    rm -f /etc/rootfs-resize
    log "could not remount / read-only, root filesystem not resized"
  fi
fi
exit 1
EOF
# Keep a copy of this script, to compare with the wiki later (its date is when it was pulled)
[ -f expand-root.sh ] && cp expand-root.sh /etc/expand-root.sh
# Keep these across a sysupgrade: drop any earlier copies of these lines, then add each once
grep -vxF -e /etc/uci-defaults/70-rootpt-resize -e /etc/uci-defaults/80-rootfs-resize \
  -e /etc/expand-root.sh /etc/sysupgrade.conf > /tmp/sysupgrade.conf.new
cat << "EOF" >> /tmp/sysupgrade.conf.new
/etc/uci-defaults/70-rootpt-resize
/etc/uci-defaults/80-rootfs-resize
/etc/expand-root.sh
EOF
cat /tmp/sysupgrade.conf.new > /etc/sysupgrade.conf && rm /tmp/sysupgrade.conf.new
# End of expand-root.sh