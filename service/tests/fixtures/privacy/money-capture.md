# Money capture 2026-12-02 (measured, coordinator)
Recordings: fansly/capture/out/privacy-{creator,fan}-money-20261202 (gitignored). Values/ids stay there.

Sale shapes captured: subscription (owner, Nov 30), tip €0.80, PPV chat image (creator €2.61 = platform floor; fan pays €2.64).
Creator net: sub €2.16 (release 12 d), tip+PPV €2.73 (release 14 d); pending €4.89; withdrawable €0.

Fan side (service.privacy.com.br):
- POST /payment/payment/tip/digital-wallet-payment (+ /tip/instant-payment seen), GET /payment/payment/price-settings/tip/EUR
- POST /chat/message/pay (PPV unlock), GET /financial/payment/check-restrictions
- GET /financial/transactionHistory, /wallet/balance, /subscriptionmanager/subscriptions/{active,previous}, /timelinequeries/purchases/{,creators/}
Creator side:
- send: socket.io wss://service-websocket.privacy.com.br/chat/ emit "image" (text = "default"); upload POST /media/temporary/createUploadUrl; in-event "saleNotice"
- reads: /chat/rooms, /chat/rooms/amount-spent, /chat/messages?roomId&usersId[]&minorSentAt
- statements: /financial/api/creatorsalesstatement/{page}/{size} + /filterOptions, /financial/transactionHistory, /financial/top-buyers
- stats: /financial/api/creatorstats/* (statsSummaryMp, daily/hourly/monthlyBillingMp, projectionMonth, salesSortedByProductTypeMp, topPostsMp, publications*)
- subscribers: /financial/api/creatorsubscribers/* (subscribersListMp/{p}/{s}, subscriberDetailsMp/{id}, rank, variation, activityHeatmapMp, …)
- balance/withdraw: /financial/withdraw/balanceMp, /withdrawmanager/withdraw/{balance,check-rules-withdraw,my-withdrawals}, /financial/BankData/bankAccounts
- hub/notifications: /financial/api/creatorhub, /notificationaction/user/getbyfilter/…, /notificationaction/user/alert/{creatorhub,leak,moderation}/{id}, /notificationfeed/notification-feed
- also hit: /vault/{medias,categories,bundles}, /eventcalendar/events, /profile/notes, /promotion/*, /profile/UserFollows, /chat/bundles/settings, /chat/configurations
Creator menu routes: /MyPrivacyStats /Follow /Banco /mywallet /Vault /calendar /settings/chat-settings /notes /promotion /collabs /settings/partners /colecoes /subscriptions
