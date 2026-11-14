package io.temporal.cockpit.finance;

import static io.temporal.cockpit.finance.Services.accounts;
import static io.temporal.cockpit.finance.Services.clearing;
import static io.temporal.cockpit.finance.Services.notices;

import io.temporal.activity.ActivityInterface;
import io.temporal.activity.ActivityMethod;
import io.temporal.cockpit.Settings;
import io.temporal.failure.ApplicationFailure;
import java.util.concurrent.ThreadLocalRandom;

@ActivityInterface
interface TransferActivities {
    @ActivityMethod(name = "hold_funds")
    void holdFunds(Transfer transfer);

    @ActivityMethod(name = "debit_account")
    String debitAccount(Transfer transfer);

    @ActivityMethod(name = "credit_account")
    String creditAccount(Transfer transfer);

    @ActivityMethod(name = "credit_payee_account")
    String creditPayeeAccount(Transfer transfer, String account);

    @ActivityMethod(name = "send_receipt")
    void sendReceipt(Transfer transfer);

    @ActivityMethod(name = "release_hold")
    void releaseHold(Transfer transfer);

    @ActivityMethod(name = "reverse_debit")
    void reverseDebit(Transfer transfer);
}

class CoreBankingTimeout extends RuntimeException {
    CoreBankingTimeout(String message) {
        super(message);
    }
}

class AccountNotFound extends RuntimeException {
    AccountNotFound(String message) {
        super(message);
    }
}

class TransferActivitiesImpl implements TransferActivities {
    // @cockpit begin fn:hold_funds
    @Override
    public void holdFunds(Transfer transfer) {
        accounts.hold(transfer.payer(), transfer.total());
    }
    // @cockpit end

    // @cockpit begin fn:debit_account
    @Override
    public String debitAccount(Transfer transfer) {
        if (ThreadLocalRandom.current().nextDouble() < Settings.paymentFailureRate()) { // @cockpit knob:payment_failure_rate
            throw new CoreBankingTimeout("core banking timeout"); // @cockpit fail:debit_account
        }
        return accounts.debit(transfer.id(), transfer.total());
    }
    // @cockpit end

    // @cockpit begin fn:credit_account
    @Override
    public String creditAccount(Transfer transfer) {
        if (Settings.shipFails()) { // @cockpit knob:ship_fails
            throw ApplicationFailure.newNonRetryableFailure( // @cockpit fail:credit_account
                    "receiving bank rejected the credit", "CreditRejected");
        }
        return clearing.credit(transfer);
    }
    // @cockpit end

    // @cockpit begin fn:credit_payee_account
    @Override
    public String creditPayeeAccount(Transfer transfer, String account) {
        if (!clearing.accountExists(account)) {
            throw new AccountNotFound("the receiving bank has no account " + account); // @cockpit fail:credit_payee_account
        }
        return clearing.credit(transfer);
    }
    // @cockpit end

    // @cockpit begin fn:send_receipt
    @Override
    public void sendReceipt(Transfer transfer) {
        notices.send(transfer.notifyAddress(), "Your transfer has been sent");
    }
    // @cockpit end

    // @cockpit begin fn:release_hold
    @Override
    public void releaseHold(Transfer transfer) {
        accounts.release(transfer.payer());
    }
    // @cockpit end

    // @cockpit begin fn:reverse_debit
    @Override
    public void reverseDebit(Transfer transfer) {
        accounts.reverse(transfer.id());
    }
    // @cockpit end
}
