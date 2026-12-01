#!/bin/bash
cd /opt/llm/sweep
exec >> results/chain.log 2>&1
[ -n "$1" ] || { echo "chain-next11: no pid to wait on"; exit 1; }
while kill -0 "$1" 2>/dev/null; do sleep 30; done
sudo systemctl stop matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next11: a coding order for IQ3_S, learned and then used"
./bench-phase.sh codeprofile fn-iq3s-2z-s expert-profile-code-iq3s.bin
if [ -f results/codeprofile.ok ]; then
  ./bench-phase.sh realwork fn-iq3s-2z-1:strata fn-iq3s-2z-c1:strata fn-iq3s-2z-h1:strata fn-iq3s-2z-hc1:strata \
    fn-iq3s-2z-2:strata fn-iq3s-2z-c2:strata
else
  echo "=== $(date -Is) chain-next11: no coding order saved, its runs skipped"
fi
sudo systemctl start matcher-5060ti matcher-roma-5060ti
echo "=== $(date -Is) chain-next11: DONE"
